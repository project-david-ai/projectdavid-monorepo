"""The operator's model limits map for the deployment's own open models (spec 016, INV-INF-13).

``MODEL_LIMITS`` is a JSON object that maps a model id to its limits, for example
``{"vllm/Qwen/Qwen3-Coder-30B-A3B-Instruct": {"context_window": 65536,
"max_completion_tokens": 8192}}``. Only ids of the deployment's own servers (``vllm/`` and
``ollama/``) are read: a managed model's limits come from its registry, and a provider's model is
never a source of the OpenAI-compatible route. Both limits are optional. The map is the operator's
configuration, never a request's.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping, Optional

LOG = logging.getLogger("projectdavid.openai_compat")

LOCAL_PROVIDERS = frozenset({"vllm", "ollama"})
# The completion cap of a local model that the map does not limit.
LOCAL_DEFAULT_COMPLETION_CAP = 4096
_MAX_ID = 256
_MAX_LIMIT = 10_000_000


@dataclass(frozen=True)
class ModelLimits:
    context_window: Optional[int] = None
    max_completion_tokens: Optional[int] = None


def _limit(value, name: str, model: str) -> Optional[int]:
    if value is None:
        return None
    if type(value) is not int or not 1 <= value <= _MAX_LIMIT:  # noqa: E721
        raise ValueError(f"MODEL_LIMITS: {name} of an entry is not a positive integer")
    return value


def parse_model_limits(raw: Optional[str]) -> Mapping[str, ModelLimits]:
    """Parse the map strictly; raise ValueError on any malformed entry."""
    if raw is None or not raw.strip():
        return MappingProxyType({})
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("MODEL_LIMITS is not a JSON object")
    parsed = {}
    for model, limits in data.items():
        if (
            not isinstance(model, str)
            or not 1 <= len(model) <= _MAX_ID
            or model != model.strip()
            or "/" not in model
            or model.split("/", 1)[0] not in LOCAL_PROVIDERS
            or not model.split("/", 1)[1]
        ):
            raise ValueError("MODEL_LIMITS names a model that is not a local model")
        if not isinstance(limits, dict) or set(limits) - {
            "context_window",
            "max_completion_tokens",
        }:
            raise ValueError("MODEL_LIMITS has an entry with unknown fields")
        parsed[model] = ModelLimits(
            _limit(limits.get("context_window"), "context_window", model),
            _limit(limits.get("max_completion_tokens"), "max_completion_tokens", model),
        )
    return MappingProxyType(parsed)


def load_model_limits() -> Mapping[str, ModelLimits]:
    """The operator's map. A malformed map is refused whole (and logged), never half read."""
    try:
        return parse_model_limits(os.getenv("MODEL_LIMITS"))
    except ValueError:
        LOG.error("OPENAI_COMPAT model limits map is malformed; no entry is used")
        return MappingProxyType({})
