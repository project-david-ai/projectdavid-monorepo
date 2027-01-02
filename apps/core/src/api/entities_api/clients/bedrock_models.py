"""Explicit managed Bedrock capabilities. No monetary rates in Core."""

import os
from dataclasses import dataclass
from types import MappingProxyType

from .deepseek_models import deepseek_model

# The day the OpenAI-compatible route first listed the managed models. `created` is a fixed
# value per model, never the time of a request; a model added later takes its own day.
LISTED_SINCE = 1797465600  # 2026-12-17T00:00:00Z
# OpenAI's limit on the stop sequences of one request.
MAX_STOP_SEQUENCES = 4
# Platform default for models with configurable reasoning_effort.
# Deliberately independent of upstream provider defaults (e.g. Bedrock's "max").
DEFAULT_REASONING_EFFORT = "low"
# The sampling a call to a model that takes it may carry, and the range that Amazon Bedrock
# documents for the two.
SAMPLING_SETTINGS = ("temperature", "top_p")
SAMPLING_RANGE = (0.0, 1.0)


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
    # Verified reasoning effort levels accepted by the upstream provider contract.
    # Empty tuple means effort is not caller-configurable for this model.
    supported_reasoning_efforts: tuple[str, ...] = ()
    # Whether a caller's `stop` is forwarded: only for a model whose endpoint was seen
    # to honour it and that hides no reasoning a stop sequence could end (research O22,
    # decided on 2026-12-18).
    stop: bool = False
    # Whether the model's host may serve the start of a prompt from an earlier request: such a
    # request carries its owner's mark (``prompt_cache``), and its contexts are built to be
    # served again. The settlement of a model without it refuses a report of cached tokens.
    prompt_reuse: bool = False
    # Canonical customer-facing identifier (`projectdavid/<slug>`). None for private
    # routes so they never receive a public alias.
    public_id: str | None = None
    # Verified support for explicit Bedrock Chat Completions prompt caching
    # (`prompt_cache_options` and text-block `prompt_cache_breakpoint`).
    prompt_caching: bool = False
    # Whether a Run's `temperature` and `top_p` reach the model. Amazon Bedrock documents both
    # for GPT-OSS and takes them as common inference parameters, as for Qwen. Kimi and Ergo set
    # their own: Kimi's provider fixes both, and Ergo is reported to accept its defaults only.
    sampling: bool = False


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
            public_id="projectdavid/ergo-1.0",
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
            public_id="projectdavid/gpt-oss-120b",
            sampling=True,
        ),
        "openai.gpt-oss-20b-1:0": BedrockModel(
            "gpt_oss",
            16000,
            r"aggregate-v1-[0-9a-f]{64}",
            _TOTALS,
            reasoning_effort="medium",
            context_window=128_000,
            prompt_reuse=True,
            public_id="projectdavid/gpt-oss-20b",
            sampling=True,
        ),
        "global.moonshotai.kimi-k3.1": BedrockModel(
            "kimi",
            262144,
            r"kimi-v1-[0-9a-f]{64}",
            _ERGO_USAGE,
            vision=True,
            reasoning_effort=DEFAULT_REASONING_EFFORT,
            supported_reasoning_efforts=(
                "none",
                "low",
                "medium",
                "high",
                "xhigh",
                "max",
            ),
            context_window=1_000_000,
            prompt_reuse=True,
            public_id="projectdavid/kimi-k3.1",
            prompt_caching=True,
        ),
        "global.moonshotai.kimi-k3": BedrockModel(
            "kimi",
            262144,
            r"kimi-v1-[0-9a-f]{64}",
            _ERGO_USAGE,
            vision=True,
            reasoning_effort=DEFAULT_REASONING_EFFORT,
            supported_reasoning_efforts=(
                "none",
                "low",
                "medium",
                "high",
                "xhigh",
                "max",
            ),
            context_window=1_000_000,
            prompt_reuse=True,
            public_id="projectdavid/kimi-k3",
            prompt_caching=True,
        ),
        # Verified native SSE and aggregate usage; commissioned managed model.
        "qwen.qwen3-next-80b-a3b": BedrockModel(
            "qwen",
            8192,
            r"aggregate-v1-[0-9a-f]{64}",
            _TOTALS,
            context_window=256_000,
            stop=True,
            public_id="projectdavid/qwen3-next-80b-a3b",
            sampling=True,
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
            public_id="projectdavid/qwen3-coder-next",
            sampling=True,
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
            public_id="projectdavid/qwen3-vl-235b-a22b",
            sampling=True,
        ),
    }
)

MANAGED_PROVIDER_INTERNAL = "bedrock"
MANAGED_PROVIDER_PUBLIC = "projectdavid"

# Internal managed route IDs (`bedrock/<upstream>`) used strictly for routing,
# accounting lineage, and billing bridge verification.
PUBLIC_MODELS = frozenset(
    f"{MANAGED_PROVIDER_INTERNAL}/{model}"
    for model, spec in MODELS.items()
    if spec.public
)

_public_to_internal: dict[str, str] = {}
_internal_to_public: dict[str, str] = {}
for _upstream, _spec in MODELS.items():
    if _spec.public_id is None:
        if _spec.public:
            raise ValueError(
                f"Public managed model {_upstream!r} requires a public_id."
            )
        continue
    if not _spec.public_id.startswith(f"{MANAGED_PROVIDER_PUBLIC}/"):
        raise ValueError(
            f"Managed public_id {_spec.public_id!r} must use the 'projectdavid/' namespace."
        )
    if _spec.public_id in _public_to_internal:
        raise ValueError(f"Duplicate managed public_id: {_spec.public_id!r}")
    _internal_id = f"{MANAGED_PROVIDER_INTERNAL}/{_upstream}"
    _public_to_internal[_spec.public_id] = _internal_id
    _internal_to_public[_internal_id] = _spec.public_id

PUBLIC_TO_INTERNAL_MODELS = MappingProxyType(_public_to_internal)
INTERNAL_TO_PUBLIC_MODELS = MappingProxyType(_internal_to_public)
PUBLIC_MODEL_IDS = frozenset(
    spec.public_id
    for spec in MODELS.values()
    if spec.public and spec.public_id is not None
)


def resolve_managed_model_id(model: str | None) -> str | None:
    """Resolve a canonical `projectdavid/` ID or legacy public `bedrock/` alias.

    Returns the internal `bedrock/<upstream>` route for registered public models,
    or None for unknown, private, or case-variant identifiers.
    """
    if not isinstance(model, str):
        return None
    candidate = model.strip()
    if not candidate:
        return None
    internal = PUBLIC_TO_INTERNAL_MODELS.get(candidate)
    if internal is not None:
        return internal
    if candidate in PUBLIC_MODELS:
        return candidate
    return None


def resolve_managed_storage_model_id(model: str | None) -> str | None:
    """Resolve a canonical/legacy managed ID for internal persistence.

    Matches `resolve_managed_model_id`; leaves all non-managed models untouched
    when callers apply `resolve_managed_storage_model_id(m) or m`.
    """
    return resolve_managed_model_id(model)


def to_public_model_id(model: str | None) -> str:
    """Project an internal managed route ID to its canonical `projectdavid/` ID.

    Leaves BYOK, self-hosted, already-canonical, and unrecognized strings unchanged.
    """
    if not isinstance(model, str):
        return "" if model is None else model
    candidate = model.strip()
    public = INTERNAL_TO_PUBLIC_MODELS.get(candidate)
    if public is not None:
        return public
    return model


def to_public_provider(provider: str | None) -> str | None:
    """Project the internal managed provider name to `projectdavid`."""
    if provider == MANAGED_PROVIDER_INTERNAL:
        return MANAGED_PROVIDER_PUBLIC
    return provider


def valid_stop(value) -> bool:
    """A list of one to MAX_STOP_SEQUENCES non-empty strings."""
    return (
        isinstance(value, list)
        and 1 <= len(value) <= MAX_STOP_SEQUENCES
        and all(isinstance(sequence, str) and sequence for sequence in value)
    )


def valid_sampling(value) -> bool:
    """A mapping of sampling settings to numbers in SAMPLING_RANGE."""
    low, high = SAMPLING_RANGE
    return isinstance(value, dict) and all(
        name in SAMPLING_SETTINGS
        and type(number) in (int, float)
        and low <= number <= high
        for name, number in value.items()
    )


def valid_prompt_cache_options(value) -> bool:
    """Allow only the verified Bedrock explicit prompt-cache options schema."""
    if not isinstance(value, dict):
        return False
    keys = set(value)
    if keys == {"mode"}:
        return value.get("mode") == "explicit"
    if keys == {"mode", "ttl"}:
        return value.get("mode") == "explicit" and value.get("ttl") == "30m"
    return False


def valid_prompt_cache_breakpoint(value) -> bool:
    """Allow only the verified Bedrock explicit breakpoint marker."""
    return (
        isinstance(value, dict)
        and set(value) == {"mode"}
        and value.get("mode") == "explicit"
    )


def managed_model(model: str) -> BedrockModel | None:
    """What the registry says of the model that a Run or a caller names, by its public id or by
    its internal route; None of any other."""
    if not isinstance(model, str):
        return None
    internal = resolve_managed_model_id(model) or model.strip()
    if not internal.startswith(f"{MANAGED_PROVIDER_INTERNAL}/"):
        return None
    return MODELS.get(internal.removeprefix(f"{MANAGED_PROVIDER_INTERNAL}/"))


def is_managed_vision_model(model: str) -> bool:
    spec = managed_model(model)
    return spec is not None and spec.vision


def may_reuse_prompts(model: str) -> bool:
    """Whether the host of a managed model may serve the start of a prompt again."""
    spec = managed_model(model)
    return spec is not None and spec.prompt_reuse


def validate_reasoning_effort(model: str | None, effort: object) -> str | None:
    """Normalize and validate an explicit reasoning_effort against model support.

    Returns None when effort is None. Raises ValueError when a non-null effort
    is requested for a model without configurable support or outside its
    verified ``supported_reasoning_efforts``.
    """
    if effort is None:
        return None
    value = getattr(effort, "value", effort)
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Invalid reasoning_effort value.")
    value = value.strip()
    spec = (managed_model(model) or deepseek_model(model)) if model else None
    supported = spec.supported_reasoning_efforts if spec is not None else ()
    if not supported:
        raise ValueError(
            "The selected model does not support configurable reasoning_effort."
        )
    if value not in supported:
        allowed = ", ".join(supported)
        raise ValueError(
            f"Unsupported reasoning_effort '{value}' for this model. "
            f"Supported values: {allowed}."
        )
    return value


def resolve_reasoning_effort(
    model: str | None,
    *,
    request_effort: object = None,
    run_effort: object = None,
    assistant_effort: object = None,
) -> str | None:
    """Resolve effective reasoning_effort in strict precedence order:

    request -> Run -> Assistant -> platform model default. None leaves it to the provider.
    """
    spec = (managed_model(model) or deepseek_model(model)) if model else None
    if spec is None or not spec.supported_reasoning_efforts:
        if request_effort is not None:
            validate_reasoning_effort(model, request_effort)
        return spec.reasoning_effort if spec is not None else None
    for candidate in (request_effort, run_effort):
        if candidate is not None:
            return validate_reasoning_effort(model, candidate)
    try:
        chosen = validate_reasoning_effort(model, assistant_effort)
    except ValueError:
        # It was chosen for the Assistant's own model: a Run of another one goes without it,
        # as its admission says.
        chosen = None
    return chosen or spec.reasoning_effort


QWEN_VL_COMMISSIONING_MODEL = "bedrock/qwen.qwen3-vl-235b-a22b"


def permits_qwen_vl_commissioning(model: str, owner_user_id: str) -> bool:
    """Temporary server-side gate for the exact authenticated Core owner.

    Qwen3 VL is public today, so no caller needs it. It stays for the day the registry takes
    the model back: a private model is then still served to the owner who is named."""
    owner = os.getenv("MANAGED_QWEN_VL_COMMISSIONING_USER_ID")
    internal = resolve_managed_model_id(model) or model
    return (
        internal == QWEN_VL_COMMISSIONING_MODEL
        and os.getenv("MANAGED_BILLING_ROUTING_ENABLED") == "true"
        and isinstance(owner_user_id, str)
        and bool(owner)
        and owner == owner.strip()
        and owner_user_id == owner
    )
