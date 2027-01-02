"""The models of DeepSeek's own API, as DeepSeek documents them (specs/005-run-execution, FR-032).

Core's name for one is ``deepseek-ai/`` and then DeepSeek's own name for it. The caller's own key
serves it, so nothing here says what it costs. A model that DeepSeek brings out later works under
its name without a release of Core: what is not known of it is left to DeepSeek.

Read on 2027-01-01 at https://api-docs.deepseek.com: ``/quick_start/pricing/`` (the models, their
windows and their limits), ``/guides/vision/`` and ``/guides/thinking_mode/``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Dict, Mapping, Optional

PREFIX = "deepseek-ai/"
BASE_URL = "https://api.deepseek.com"
#: The efforts that the API takes, behind Core's own word for a reply without thinking.
NO_THINKING = "none"
EFFORTS = (NO_THINKING, "low", "high", "max")


@dataclass(frozen=True)
class DeepSeekModel:
    """What is known of a model; None where that is for DeepSeek to say."""

    context_window: Optional[int] = None
    completion_cap: Optional[int] = None
    #: Whether it reads images.
    vision: Optional[bool] = None
    supported_reasoning_efforts: tuple = EFFORTS
    #: What it thinks with where nobody chose: DeepSeek's own default, so nothing is sent.
    reasoning_effort: Optional[str] = None


MODELS: Mapping[str, DeepSeekModel] = MappingProxyType(
    {
        "deepseek-flash": DeepSeekModel(1_048_576, 393_216, vision=True),
        "deepseek-v4-pro": DeepSeekModel(1_048_576, 393_216, vision=False),
    }
)
#: What a model is taken to be that came out after this release.
NEWER = DeepSeekModel()

#: The names that DeepSeek took back, and when.
RETIRED = MappingProxyType(
    {"deepseek-chat": "2026-07-24", "deepseek-reasoner": "2026-07-24"}
)
_A_NAME = re.compile(r"deepseek-[a-z0-9]+(?:[.-][a-z0-9]+)*")

_CHOICES = " or ".join(PREFIX + name for name in MODELS)
TEXT_RETIRED = "DeepSeek ended the model {name} on {day}: choose " + _CHOICES + "."
TEXT_UNKNOWN = (
    "DeepSeek's own API (deepseek-ai/) has no model of this name: choose "
    + _CHOICES
    + ". The models of DeepSeek that Together AI or Hyperbolic host begin with that provider's name."
)
TEXT_NO_IMAGES = (
    "This DeepSeek model reads text only: choose "
    + " or ".join(PREFIX + name for name, model in MODELS.items() if model.vision)
    + " for a conversation with images."
)


def is_deepseek(model: Any) -> bool:
    """Whether a model's name is one of DeepSeek's own API, however it is spelt."""
    return isinstance(model, str) and model.strip().lower().startswith(PREFIX)


def refusal(model: Any) -> Optional[str]:
    """The fixed words that refuse a name of DeepSeek's own API, or None: for a model that the API
    serves, and for every model of another provider."""
    if not is_deepseek(model):
        return None
    name = model.strip()
    native = name[len(PREFIX) :]
    if day := RETIRED.get(native):
        return TEXT_RETIRED.format(name=native, day=day)
    if not name.startswith(PREFIX) or not _A_NAME.fullmatch(native):
        return TEXT_UNKNOWN
    return None


def deepseek_model(model: Any) -> Optional[DeepSeekModel]:
    """What is known of the model that Core's name ``model`` stands for; None where DeepSeek's own
    API does not serve it."""
    if not is_deepseek(model) or refusal(model):
        return None
    return MODELS.get(model.strip()[len(PREFIX) :], NEWER)


def thinking(effort: Optional[str]) -> Dict[str, Any]:
    """What a request says of the model's thinking: nothing where nobody chose an effort."""
    if effort is None:
        return {}
    if effort == NO_THINKING:
        return {"thinking": {"type": "disabled"}}
    return {"thinking": {"type": "enabled"}, "reasoning_effort": effort}
