"""Models that Core knows the name of and does not serve (spec 005 T066, GAP-160).

DeepSeek's own API (``deepseek-ai/``) had a chat-only path beside the engine that could not be
built: every request for it failed and left its Run ``queued``, which blocked the Run's thread. It
is refused, at Run admission and at the completions route, until the engine serves it. The models
of the same maker that Together AI and Hyperbolic host (``together-ai/deepseek-ai/...``) are
served as before.
"""

from __future__ import annotations

from typing import Any, Optional

TEXT_UNSERVED = "DeepSeek's own API (deepseek-ai/) is not served: choose another model."


def unserved_reason(model: Any) -> Optional[str]:
    """The fixed words that refuse ``model``, or None when Core serves it."""
    if isinstance(model, str) and model.strip().lower().startswith("deepseek-ai/"):
        return TEXT_UNSERVED
    return None
