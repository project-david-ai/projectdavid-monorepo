"""Models that Core knows not to be served (spec 005 T066 and FR-032, GAP-160).

A Run of such a model would be stored and then fail, and block its thread meanwhile. So Run
admission, the completions route and the selector refuse it before anything is written, in words
that name the models to choose from. These are the names of DeepSeek's own API (``deepseek-ai/``)
that DeepSeek ended or never had (``clients/deepseek_models.py``). Whether another provider has a
model is for that provider to say.
"""

from __future__ import annotations

from typing import Any, Optional

from src.api.entities_api.clients import deepseek_models


def unserved_reason(model: Any) -> Optional[str]:
    """The fixed words that refuse ``model``, or None when nothing is known against it."""
    return deepseek_models.refusal(model)
