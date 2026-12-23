"""Explicit managed Bedrock capabilities. No monetary rates in Core."""

import os
from dataclasses import dataclass
from types import MappingProxyType

# The day the OpenAI-compatible route first listed the managed models. `created` is a fixed
# value per model, never the time of a request; a model added later takes its own day.
LISTED_SINCE = 1797465600  # 2026-12-17T00:00:00Z
# OpenAI's limit on the stop sequences of one request.
MAX_STOP_SEQUENCES = 4


@dataclass(frozen=True)
class BedrockModel:
    family: str
    completion_cap: int
    tariff_pattern: str
    required_usage: tuple[str, ...]
    public: bool = True
    runtime_region: str | None = None
    vision: bool = False
    # What the OpenAI-compatible route shows (spec 016). The context window is the
    # figure that the provider's documentation gives for the model (research O18), a
    # rounded figure stated as its lower bound (256K as 256,000, 1M as 1,000,000), or
    # the limit that the provider's endpoint reported in a live check (O22). The
    # maintainer's capability data replaces any value that it contradicts (research M8).
    context_window: int | None = None
    created: int = LISTED_SINCE
    tools: bool = True
    # The effort the Run path sends for the family; None when the family takes none.
    reasoning_effort: str | None = None
    # Whether a caller's `stop` is forwarded: only for a model whose endpoint was seen
    # to honour it and that hides no reasoning a stop sequence could end (research O22,
    # decided on 2026-12-18).
    stop: bool = False
    # Whether the model's host may serve the start of a prompt from an earlier request: such a
    # request carries its owner's mark (``prompt_cache``), and its contexts are built to be
    # served again. The settlement of a model without it refuses a report of cached tokens.
    prompt_reuse: bool = False


_TOTALS = ("input_tokens", "output_tokens", "total_tokens")
_ERGO_USAGE = _TOTALS + (
    "cached_input_tokens",
    "cache_write_input_tokens",
    "reasoning_output_tokens",
)
MODELS = MappingProxyType(
    {
        "global.amazon.ergo-1.0": BedrockModel(
            "ergo",
            131072,
            r"ergo-v[12]-[0-9a-f]{64}",
            _ERGO_USAGE,
            reasoning_effort="medium",
            context_window=1_048_568,
            prompt_reuse=True,
        ),
        "us.amazon.ergo-1.0": BedrockModel(
            "ergo",
            131072,
            r"ergo-v[12]-[0-9a-f]{64}",
            _ERGO_USAGE,
            False,
            reasoning_effort="medium",
            context_window=1_048_568,
            prompt_reuse=True,
        ),
        "openai.gpt-oss-120b-1:0": BedrockModel(
            "gpt_oss",
            16000,
            r"aggregate-v1-[0-9a-f]{64}",
            _TOTALS,
            reasoning_effort="medium",
            context_window=128_000,
            prompt_reuse=True,
        ),
        "openai.gpt-oss-20b-1:0": BedrockModel(
            "gpt_oss",
            16000,
            r"aggregate-v1-[0-9a-f]{64}",
            _TOTALS,
            reasoning_effort="medium",
            context_window=128_000,
            prompt_reuse=True,
        ),
        "global.moonshotai.kimi-k3.1": BedrockModel(
            "kimi",
            2048,
            r"kimi-v1-[0-9a-f]{64}",
            _ERGO_USAGE,
            vision=True,
            reasoning_effort="low",
            context_window=1_000_000,
            prompt_reuse=True,
        ),
        "global.moonshotai.kimi-k3": BedrockModel(
            "kimi",
            2048,
            r"kimi-v1-[0-9a-f]{64}",
            _ERGO_USAGE,
            vision=True,
            reasoning_effort="low",
            context_window=1_000_000,
            prompt_reuse=True,
        ),
        # Verified native SSE and aggregate usage; commissioned managed model.
        "qwen.qwen3-next-80b-a3b": BedrockModel(
            "qwen",
            8192,
            r"aggregate-v1-[0-9a-f]{64}",
            _TOTALS,
            context_window=256_000,
            stop=True,
        ),
        # London standard inference; commissioned managed model.
        "qwen.qwen3-coder-next": BedrockModel(
            "qwen",
            16384,
            r"aggregate-v1-[0-9a-f]{64}",
            _TOTALS,
            runtime_region="eu-west-2",
            context_window=262_144,
            stop=True,
        ),
        # Verified native SSE, multimodal context, storage and wallet settlement.
        "qwen.qwen3-vl-235b-a22b": BedrockModel(
            "qwen",
            2048,
            r"aggregate-v1-[0-9a-f]{64}",
            _TOTALS,
            public=True,
            runtime_region="eu-west-1",
            vision=True,
            context_window=256_000,
        ),
    }
)
PUBLIC_MODELS = frozenset(
    f"bedrock/{model}" for model, spec in MODELS.items() if spec.public
)


def valid_stop(value) -> bool:
    """A list of one to MAX_STOP_SEQUENCES non-empty strings."""
    return (
        isinstance(value, list)
        and 1 <= len(value) <= MAX_STOP_SEQUENCES
        and all(isinstance(sequence, str) and sequence for sequence in value)
    )


def managed_model(model: str) -> BedrockModel | None:
    """What the registry says of the model that a Run or a caller names; None of any other."""
    if not isinstance(model, str) or not model.startswith("bedrock/"):
        return None
    return MODELS.get(model.removeprefix("bedrock/"))


def is_managed_vision_model(model: str) -> bool:
    spec = managed_model(model)
    return spec is not None and spec.vision


def may_reuse_prompts(model: str) -> bool:
    """Whether the host of a managed model may serve the start of a prompt again."""
    spec = managed_model(model)
    return spec is not None and spec.prompt_reuse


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
