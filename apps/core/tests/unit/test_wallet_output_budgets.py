"""Regression tests for provider-capacity defaults and typed terminal error codes."""

from unittest.mock import Mock

import pytest

from src.api.entities_api.clients.bedrock_models import MODELS
from src.api.entities_api.clients.call_faults import BrokenAnswer
from src.api.entities_api.orchestration.workers.base_workers.ergo_base import (
    ErgoBaseWorker,
)
from src.api.entities_api.orchestration.workers.bedrock import (
    bedrock_gpt_oss,
    bedrock_kimi,
    bedrock_qwen,
)
from src.api.entities_api.utilities.safe_errors import (
    ContextWindowExceeded,
    InsufficientManagedCredit,
    OutputLimitExceeded,
    ProviderConfigError,
    terminal_error_code,
)


def test_ergo_default_matches_provider_capacity():
    spec = MODELS["global.amazon.ergo-1.0"]
    assert ErgoBaseWorker.DEFAULT_MAX_COMPLETION_TOKENS == spec.completion_cap == 131072
    assert ErgoBaseWorker.completion_limit(None) == 131072


@pytest.mark.parametrize(
    "worker_cls,model,expected",
    [
        (bedrock_gpt_oss.BedrockGptOssWorker, "openai.gpt-oss-120b-1:0", 16000),
        (bedrock_gpt_oss.BedrockGptOssWorker, "openai.gpt-oss-20b-1:0", 16000),
        (bedrock_qwen.BedrockQwenWorker, "qwen.qwen3-next-80b-a3b", 8192),
        (bedrock_qwen.BedrockQwenWorker, "qwen.qwen3-coder-next", 16384),
        (bedrock_qwen.BedrockQwenWorker, "qwen.qwen3-vl-235b-a22b", 2048),
        (bedrock_kimi.BedrockKimiWorker, "global.moonshotai.kimi-k3.1", 262144),
        (bedrock_kimi.BedrockKimiWorker, "global.moonshotai.kimi-k3", 262144),
    ],
)
def test_managed_worker_defaults_use_completion_cap(worker_cls, model, expected):
    worker = object.__new__(worker_cls)
    worker._research_output_role = None
    assert (
        worker._managed_request_options(model, None)["max_completion_tokens"]
        == expected
    )
    assert MODELS[model].completion_cap == expected


def test_terminal_error_code_allowlist():
    assert terminal_error_code(InsufficientManagedCredit()) == "insufficient_credit"
    assert terminal_error_code(OutputLimitExceeded()) == "output_limit_exceeded"
    assert terminal_error_code(ContextWindowExceeded()) == "context_window_exceeded"
    assert terminal_error_code(ProviderConfigError()) == "provider_config_error"
    # The words of an exception give no code: they may be a server's (spec 005 FR-025).
    assert terminal_error_code(BrokenAnswer("broke off (length)")) is None
    assert terminal_error_code(ValueError("model_context_window_exceeded")) is None
    assert terminal_error_code(RuntimeError("max_tokens is too large")) is None
    assert terminal_error_code(RuntimeError("secret internal failure")) is None
    assert terminal_error_code(Mock()) is None
