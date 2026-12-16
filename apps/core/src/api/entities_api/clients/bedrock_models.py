"""Explicit managed Bedrock capabilities. No monetary rates in Core."""

import os
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class BedrockModel:
    family: str
    completion_cap: int
    tariff_pattern: str
    required_usage: tuple[str, ...]
    public: bool = True
    runtime_region: str | None = None
    vision: bool = False


_TOTALS = ("input_tokens", "output_tokens", "total_tokens")
_ERGO_USAGE = _TOTALS + (
    "cached_input_tokens",
    "cache_write_input_tokens",
    "reasoning_output_tokens",
)
MODELS = MappingProxyType(
    {
        "global.amazon.ergo-1.0": BedrockModel(
            "ergo", 131072, r"ergo-v[12]-[0-9a-f]{64}", _ERGO_USAGE
        ),
        "us.amazon.ergo-1.0": BedrockModel(
            "ergo", 131072, r"ergo-v[12]-[0-9a-f]{64}", _ERGO_USAGE, False
        ),
        "openai.gpt-oss-120b-1:0": BedrockModel(
            "gpt_oss", 16000, r"aggregate-v1-[0-9a-f]{64}", _TOTALS
        ),
        "openai.gpt-oss-20b-1:0": BedrockModel(
            "gpt_oss", 16000, r"aggregate-v1-[0-9a-f]{64}", _TOTALS
        ),
        "global.moonshotai.kimi-k3.1": BedrockModel(
            "kimi", 2048, r"kimi-v1-[0-9a-f]{64}", _ERGO_USAGE
        ),
        "global.moonshotai.kimi-k3": BedrockModel(
            "kimi", 2048, r"kimi-v1-[0-9a-f]{64}", _ERGO_USAGE
        ),
        # Verified native SSE and aggregate usage; commissioned managed model.
        "qwen.qwen3-next-80b-a3b": BedrockModel(
            "qwen", 8192, r"aggregate-v1-[0-9a-f]{64}", _TOTALS
        ),
        # London standard inference; commissioned managed model.
        "qwen.qwen3-coder-next": BedrockModel(
            "qwen",
            16384,
            r"aggregate-v1-[0-9a-f]{64}",
            _TOTALS,
            runtime_region="eu-west-2",
        ),
        # Private candidate until storage, context and wallet acceptance.
        "qwen.qwen3-vl-235b-a22b": BedrockModel(
            "qwen",
            2048,
            r"aggregate-v1-[0-9a-f]{64}",
            _TOTALS,
            public=False,
            runtime_region="eu-west-1",
            vision=True,
        ),
    }
)
PUBLIC_MODELS = frozenset(
    f"bedrock/{model}" for model, spec in MODELS.items() if spec.public
)


def is_managed_vision_model(model: str) -> bool:
    if not isinstance(model, str) or not model.startswith("bedrock/"):
        return False
    spec = MODELS.get(model.removeprefix("bedrock/"))
    return spec is not None and spec.vision


QWEN_VL_COMMISSIONING_MODEL = "bedrock/qwen.qwen3-vl-235b-a22b"


def permits_qwen_vl_commissioning(model: str, owner_user_id: str) -> bool:
    """Temporary server-side gate for the exact authenticated Core owner."""
    owner = os.getenv("MANAGED_QWEN_VL_COMMISSIONING_USER_ID")
    return (
        model == QWEN_VL_COMMISSIONING_MODEL
        and os.getenv("MANAGED_BILLING_ROUTING_ENABLED") == "true"
        and isinstance(owner_user_id, str)
        and bool(owner)
        and owner == owner.strip()
        and owner_user_id == owner
    )
