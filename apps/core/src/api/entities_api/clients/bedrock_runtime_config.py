"""Operator-owned Bedrock settings; never accept credentials from a request."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .bedrock_models import MODELS

_ENDPOINT = re.compile(
    r"https://bedrock-runtime\.[a-z0-9]+(?:-[a-z0-9]+)+\.amazonaws\.com/openai/v1"
)
_MAX_TOKEN_BYTES = 16_384
_UNAVAILABLE = "Inference provider unavailable."


def is_bedrock_runtime_url(url: str) -> bool:
    """Recognize AWS Bedrock hosts independently of client cache or caller model."""
    host = urlsplit(url).hostname or ""
    return host.startswith(("bedrock-runtime.", "bedrock-mantle.")) and host.endswith(
        (".amazonaws.com", ".amazonaws.com.cn", ".api.aws")
    )


@dataclass(frozen=True)
class BedrockRuntimeConfig:
    base_url: str
    api_key: str = field(repr=False)

    @classmethod
    def load(cls) -> BedrockRuntimeConfig:
        # No automatic credential generation, AWS metadata access, or fallback
        # to a caller's token. The optional file is mounted into the API only.
        if os.getenv("BEDROCK_ENABLED", "false").strip().lower() != "true":
            raise RuntimeError(_UNAVAILABLE)
        url = os.getenv("BEDROCK_BASE_URL", "").strip().rstrip("/")
        if not _ENDPOINT.fullmatch(url):
            raise RuntimeError(_UNAVAILABLE)
        path = Path(os.getenv("BEDROCK_API_KEY_FILE", ""))
        if not path.is_absolute():
            raise RuntimeError(_UNAVAILABLE)
        try:
            if not path.is_file():
                raise ValueError("Invalid credential file")
            with path.open("rb") as handle:
                raw = handle.read(_MAX_TOKEN_BYTES + 1)
            if len(raw) > _MAX_TOKEN_BYTES:
                raise ValueError("Invalid credential length")
            token = raw.decode("ascii").strip()
            if not token or any(not 33 <= ord(c) <= 126 for c in token):
                raise ValueError("Invalid credential")
            if token.lower() in {"replace_me", "changeme", "default", "placeholder"}:
                raise ValueError("Invalid credential")
        except (OSError, UnicodeError, ValueError):
            raise RuntimeError(_UNAVAILABLE) from None
        return cls(base_url=url, api_key=token)

    @classmethod
    def load_for_model(cls, model: str) -> BedrockRuntimeConfig:
        """Resolve only registry-owned regional overrides; never fall back."""
        spec = MODELS.get(model)
        if spec is None:
            raise RuntimeError(_UNAVAILABLE)
        config = cls.load()
        if spec.runtime_region is None:
            return config
        url = f"https://bedrock-runtime.{spec.runtime_region}.amazonaws.com/openai/v1"
        if not _ENDPOINT.fullmatch(url):
            raise RuntimeError(_UNAVAILABLE)
        return cls(base_url=url, api_key=config.api_key)
