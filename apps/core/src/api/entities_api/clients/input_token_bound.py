"""Conservative offline input-token upper bound for managed Bedrock admission.

Uses the Rust-backed ``gpt2`` fast tokenizer from ``transformers``/``tokenizers``
when its local cache is baked into the image (zero runtime network calls),
multiplied by a conservative safety margin plus template framing overhead.
If the local cache is absent, strictly falls back to the ASCII-escaped JSON
byte count (1 token >= 1 byte) so admission never under-reserves or downloads
at runtime.
"""

import json
import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

# Fixed allowance per image block instead of tokenizing base64 payloads.
ESTIMATED_TOKENS_PER_IMAGE = 16_384
# Headroom for chat-template special tokens and provider wrapper framing.
INPUT_TOKEN_TEMPLATE_OVERHEAD = 1_024
# gpt2 (50k vocab) already exceeds modern 100k-200k BPE tokenizers across code,
# CJK, digits, punctuation and whitespace; 1.15 covers ASCII prose/single-chars.
TOKENIZER_SAFETY_MARGIN = 1.15
DEFAULT_HF_CACHE_DIR = "/opt/hf-cache"
_TOKENIZER_NAME = "gpt2"


def _json_bytes(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=True, separators=(",", ":")))


def _serialize_message_without_images(message: Any) -> tuple[str, int]:
    """Serialize a message to compact JSON text while counting images separately."""
    if not isinstance(message, dict):
        return json.dumps(message, ensure_ascii=True, separators=(",", ":")), 0
    content = message.get("content")
    images = 0
    if isinstance(content, list):
        blocks = []
        for block in content:
            if isinstance(block, dict) and block.get("type") in ("image_url", "image"):
                images += 1
                block = {"type": "image_url", "image_url": {"url": ""}}
            blocks.append(block)
        message = {**message, "content": blocks}
    return json.dumps(message, ensure_ascii=True, separators=(",", ":")), images


@lru_cache(maxsize=1)
def _load_offline_backend_tokenizer():
    """Load the pre-baked Rust gpt2 tokenizer without network access."""
    try:
        from transformers import AutoTokenizer

        cache_dir = os.environ.get("HF_HOME") or DEFAULT_HF_CACHE_DIR
        kwargs: dict[str, Any] = {"use_fast": True, "local_files_only": True}
        if Path(cache_dir).is_dir():
            # transformers expects hub/ under HF_HOME or an explicit cache_dir.
            hub_dir = Path(cache_dir) / "hub"
            kwargs["cache_dir"] = str(hub_dir if hub_dir.is_dir() else cache_dir)
        tok = AutoTokenizer.from_pretrained(_TOKENIZER_NAME, **kwargs)  # nosec B615
        backend = getattr(tok, "backend_tokenizer", None)
        return backend
    except Exception:
        return None


def _count_text_tokens(text: str, backend: Any) -> int:
    # Call the Rust backend directly to avoid transformers' max_len warning spam.
    return len(backend.encode(text, add_special_tokens=False).ids)


def estimate_input_token_bound(payload: dict, *, context_window: int) -> int:
    """Return a conservative upper bound in [1, context_window] on prompt tokens.

    Prefers the baked offline ``gpt2`` Rust tokenizer (with ``TOKENIZER_SAFETY_MARGIN``)
    and falls back strictly to ASCII-escaped JSON bytes when unavailable.
    """
    messages = payload.get("messages") or []
    envelope: dict[str, Any] = {
        "messages": [],
        "tools": payload.get("tools") or [],
    }
    for key in ("tool_choice", "response_format"):
        if key in payload:
            envelope[key] = payload[key]

    backend = _load_offline_backend_tokenizer()
    if backend is not None:
        raw_tokens = _count_text_tokens(
            json.dumps(envelope, ensure_ascii=True, separators=(",", ":")), backend
        )
        total_images = 0
        for msg in messages:
            text, images = _serialize_message_without_images(msg)
            raw_tokens += _count_text_tokens(text, backend)
            total_images += images
        estimate = (
            math.ceil(raw_tokens * TOKENIZER_SAFETY_MARGIN)
            + total_images * ESTIMATED_TOKENS_PER_IMAGE
            + INPUT_TOKEN_TEMPLATE_OVERHEAD
        )
        return min(context_window, max(1, estimate))

    # Strict offline fallback: 1 token >= 1 ASCII-escaped JSON byte.
    total_bytes = _json_bytes(envelope)
    total_images = 0
    for msg in messages:
        text, images = _serialize_message_without_images(msg)
        total_bytes += len(text)
        total_images += images
    total_bytes += max(0, len(messages) - 1)
    estimate = (
        total_bytes
        + total_images * ESTIMATED_TOKENS_PER_IMAGE
        + INPUT_TOKEN_TEMPLATE_OVERHEAD
    )
    return min(context_window, max(1, estimate))
