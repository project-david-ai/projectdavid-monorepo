"""Explicit managed Bedrock capabilities. No monetary rates in Core."""

from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class BedrockModel:
    family: str
    completion_cap: int
    tariff_pattern: str
    required_usage: tuple[str, ...]
    public: bool = True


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
    }
)
PUBLIC_MODELS = frozenset(
    f"bedrock/{model}" for model, spec in MODELS.items() if spec.public
)
