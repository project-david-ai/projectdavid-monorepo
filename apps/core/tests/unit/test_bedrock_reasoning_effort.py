"""Offline unit tests for BedrockModel reasoning effort capability metadata."""

from src.api.entities_api.clients.bedrock_models import MODELS


def test_kimi_models_declare_verified_supported_reasoning_efforts():
    expected = ("none", "low", "medium", "high", "xhigh", "max")
    for model_id in ("global.moonshotai.kimi-k3.1", "global.moonshotai.kimi-k3"):
        spec = MODELS[model_id]
        assert spec.supported_reasoning_efforts == expected
        # Platform default and output cap stay unchanged until orchestration & billing align.
        assert spec.reasoning_effort == "low"
        assert spec.completion_cap == 2048


def test_other_models_keep_empty_supported_reasoning_efforts():
    for model_id, spec in MODELS.items():
        if model_id in ("global.moonshotai.kimi-k3.1", "global.moonshotai.kimi-k3"):
            continue
        assert spec.supported_reasoning_efforts == ()
