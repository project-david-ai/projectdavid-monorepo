"""Unit tests for reasoning_effort precedence, worker options, and compat API."""

import json

import pytest

from src.api.entities_api.clients.bedrock_models import (
    DEFAULT_REASONING_EFFORT,
    MODELS,
    resolve_reasoning_effort,
)
from src.api.entities_api.orchestration.workers.bedrock.bedrock_kimi import (
    BedrockKimiWorker,
)
from src.api.entities_api.services import openai_compat_service as compat


@pytest.mark.parametrize(
    "model",
    ["bedrock/global.moonshotai.kimi-k3.1", "bedrock/global.moonshotai.kimi-k3"],
)
def test_resolve_reasoning_effort_precedence_and_platform_default(model):
    # Platform default is independent of Bedrock's upstream "max" default
    assert DEFAULT_REASONING_EFFORT == "low"
    assert resolve_reasoning_effort(model) == "low"

    # AssistantCache default applies when Run and request omit
    assert resolve_reasoning_effort(model, assistant_effort="medium") == "medium"

    # Run overrides Assistant
    assert (
        resolve_reasoning_effort(model, run_effort="high", assistant_effort="medium")
        == "high"
    )

    # StreamRequest overrides Run and Assistant
    assert (
        resolve_reasoning_effort(
            model,
            request_effort="xhigh",
            run_effort="high",
            assistant_effort="medium",
        )
        == "xhigh"
    )

    # None disables thinking cleanly
    assert resolve_reasoning_effort(model, request_effort="none") == "none"

    # Invalid value rejected
    with pytest.raises(ValueError, match="Unsupported reasoning_effort 'minimal'"):
        resolve_reasoning_effort(model, request_effort="minimal")


def test_resolve_reasoning_effort_non_reasoning_model():
    assert resolve_reasoning_effort("bedrock/global.amazon.ergo-1.0") == "medium"
    with pytest.raises(ValueError, match="does not support configurable"):
        resolve_reasoning_effort("bedrock/global.amazon.ergo-1.0", request_effort="max")


@pytest.mark.parametrize(
    "model_id", ["global.moonshotai.kimi-k3.1", "global.moonshotai.kimi-k3"]
)
def test_bedrock_kimi_worker_managed_request_options(model_id):
    worker = BedrockKimiWorker.__new__(BedrockKimiWorker)
    # Omitted -> platform default "low"
    opts_default = worker._managed_request_options(model_id, 512)
    assert opts_default["reasoning_effort"] == "low"
    assert opts_default["max_completion_tokens"] == 512

    # Explicit override propagates
    for level in ("none", "low", "medium", "high", "xhigh", "max"):
        opts = worker._managed_request_options(model_id, 512, reasoning_effort=level)
        assert opts["reasoning_effort"] == level

    # Unsupported value fails closed
    with pytest.raises(ValueError, match="Unsupported reasoning_effort 'minimal'"):
        worker._managed_request_options(model_id, 512, reasoning_effort="minimal")


def test_openai_compat_accepts_kimi_levels_and_advertises_supported_efforts():
    for level in ("none", "low", "medium", "high", "xhigh", "max"):
        req = compat.parse_request(
            json.dumps(
                {
                    "model": "projectdavid/kimi-k3.1",
                    "messages": [{"role": "user", "content": "hi"}],
                    "reasoning_effort": level,
                }
            ).encode()
        )
        assert req.reasoning_effort == level

    # minimal rejected by parser
    with pytest.raises(compat.CompatError):
        compat.parse_request(
            json.dumps(
                {
                    "model": "projectdavid/kimi-k3.1",
                    "messages": [{"role": "user", "content": "hi"}],
                    "reasoning_effort": "minimal",
                }
            ).encode()
        )

    spec = MODELS["global.moonshotai.kimi-k3.1"]
    entry = compat.CatalogueEntry(
        id=spec.public_id,
        source="managed",
        cap=spec.completion_cap,
        context_window=spec.context_window,
        tools=spec.tools,
        vision=spec.vision,
        reasoning_effort=spec.reasoning_effort,
        supported_reasoning_efforts=spec.supported_reasoning_efforts,
        stop=spec.stop,
        internal_id="bedrock/global.moonshotai.kimi-k3.1",
    )
    desc = entry.describe()
    assert desc["supports_reasoning_effort"] is True
    assert desc["supported_reasoning_efforts"] == [
        "none",
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
    ]
