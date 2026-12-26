"""Fail-closed normalization for commissioned managed vision models.

Local commissioning limits, not advertised provider limits. Call after context
truncation and before financial admission or provider dispatch. No URL fetching.
"""

import base64
import binascii
import json
from io import BytesIO

from src.api.entities_api.utilities.safe_errors import SafeError

from .bedrock_models import valid_prompt_cache_breakpoint

MAX_IMAGES = 4
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 16_000_000
MAX_DIMENSION = 8192
_FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG"}


class ManagedVisionRefused(SafeError, ValueError):
    """What Core itself does not send to a vision model, in words for the one who asked for it:
    nothing was claimed, held or dispatched."""


class ManagedVisionTooLong(ManagedVisionRefused):
    """More than Core sends to a vision model in one request (``MAX_ESTIMATED_INPUT_TOKENS``)."""

    code = "context_window_exceeded"


def _validated_image(uri):
    if not isinstance(uri, str):
        raise ManagedVisionRefused("Invalid image data URI")
    prefix, sep, payload = uri.partition(",")
    mime = prefix.removeprefix("data:").removesuffix(";base64")
    if not sep or mime not in _FORMATS or prefix != f"data:{mime};base64":
        raise ManagedVisionRefused("Managed vision requires a PNG or JPEG data URI")
    if not payload or len(payload) > 4 * ((MAX_IMAGE_BYTES + 2) // 3):
        raise ManagedVisionRefused("Image exceeds byte limit or is empty")
    try:
        raw = base64.b64decode(payload, validate=True)
    except (ValueError, binascii.Error):
        raise ManagedVisionRefused("Invalid image encoding") from None
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        raise ManagedVisionRefused("Image exceeds byte limit or is empty")
    # Imported only for managed vision. Missing decoder fails closed.
    from PIL import Image, ImageFile

    if ImageFile.LOAD_TRUNCATED_IMAGES:
        raise ValueError("Strict image decoder unavailable")
    try:
        with Image.open(BytesIO(raw), formats=[_FORMATS[mime]]) as image:
            width, height = image.size
            if (
                not 0 < width <= MAX_DIMENSION
                or not 0 < height <= MAX_DIMENSION
                or width * height > MAX_PIXELS
                or getattr(image, "n_frames", 1) != 1
            ):
                raise ManagedVisionRefused(
                    "Image dimensions or frame count exceed limits"
                )
            image.verify()
        # verify() alone does not decode every image format completely.
        with Image.open(BytesIO(raw), formats=[_FORMATS[mime]]) as image:
            image.load()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise ManagedVisionRefused("Invalid or unsupported image data") from None
    return len(raw)


def normalise_managed_for_chat(
    messages, *, allow_prompt_cache_breakpoint: bool = False
):
    """Preserve complete user image context or reject before dispatch.

    Text and tool messages retain their original fields. Unlike legacy BYOK
    normalization, never silently drop an image or unknown block.
    """
    result = []
    count = total_bytes = 0
    for message in messages:
        content = message.get("content")
        if not isinstance(content, list):
            result.append(message)
            continue
        blocks = []
        for block in content:
            if not isinstance(block, dict):
                raise ManagedVisionRefused("Invalid multimodal block")
            kind = block.get("type")
            if kind == "text" and isinstance(block.get("text"), str):
                extra = set(block) - {"type", "text"}
                if not extra:
                    blocks.append({"type": "text", "text": block["text"]})
                    continue
                if (
                    allow_prompt_cache_breakpoint
                    and extra == {"prompt_cache_breakpoint"}
                    and valid_prompt_cache_breakpoint(
                        block.get("prompt_cache_breakpoint")
                    )
                ):
                    blocks.append(
                        {
                            "type": "text",
                            "text": block["text"],
                            "prompt_cache_breakpoint": {"mode": "explicit"},
                        }
                    )
                    continue
                raise ManagedVisionRefused("Unsupported text block fields")
            if message.get("role") != "user" or kind not in ("image", "image_url"):
                raise ManagedVisionRefused("Unsupported multimodal block")
            if kind == "image":
                uri = block.get("image")
            else:
                source = block.get("image_url")
                if not isinstance(source, dict) or set(source) != {"url"}:
                    raise ManagedVisionRefused("Invalid image URL block")
                uri = source["url"]
            count += 1
            if count > MAX_IMAGES:
                raise ManagedVisionRefused("Too many images in context")
            total_bytes += _validated_image(uri)
            if total_bytes > MAX_TOTAL_BYTES:
                raise ManagedVisionRefused("Image context exceeds byte limit")
            blocks.append({"type": "image_url", "image_url": {"url": uri}})
        if not blocks:
            raise ManagedVisionRefused("Empty multimodal content")
        result.append({**message, "content": blocks})
    return result


# Conservative local admission policy. These are not AWS tokenizer guarantees.
# Public activation requires independent verification of the financial ceiling.
# A token is at least a byte, so a request of so many bytes holds no more tokens.
MAX_ESTIMATED_INPUT_TOKENS = 1_000_000
ESTIMATED_TOKENS_PER_IMAGE = 16_384
# Reserve headroom for chat-template special tokens and provider wrapper framing.
INPUT_TOKEN_TEMPLATE_OVERHEAD = 1_024
#: The limit in words, for whoever meets it.
LIMIT = (
    f"at most {MAX_ESTIMATED_INPUT_TOKENS:,} bytes of messages and tools, each image counting "
    f"as {ESTIMATED_TOKENS_PER_IMAGE:,}"
)
TOO_LONG = (
    f"The conversation is longer than this model is sent here: {LIMIT}. "
    "Start a new conversation or choose another model."
)


def _json_bytes(value) -> int:
    return len(json.dumps(value, ensure_ascii=True, separators=(",", ":")))


def message_size(message) -> int:
    """What a message counts for: the bytes of its JSON, and for each image a fixed allowance
    instead of its data."""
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
    return _json_bytes(message) + images * ESTIMATED_TOKENS_PER_IMAGE


def estimate_input_token_bound(payload: dict, *, context_window: int) -> int:
    """Conservative upper bound on provider-reported input tokens for a request.

    A token is at least one ASCII-escaped JSON byte. Images use the fixed
    ``ESTIMATED_TOKENS_PER_IMAGE`` allowance rather than base64 length, and
    ``INPUT_TOKEN_TEMPLATE_OVERHEAD`` covers chat-template/provider framing.
    The result is clamped to ``context_window``, which the provider enforces.
    """
    messages = payload.get("messages") or []
    envelope = {
        "messages": [],
        "tools": payload.get("tools") or [],
    }
    for key in ("tool_choice", "response_format"):
        if key in payload:
            envelope[key] = payload[key]
    estimate = (
        _json_bytes(envelope)
        + sum(
            message_size(m) if isinstance(m, dict) else _json_bytes(m) for m in messages
        )
        + max(0, len(messages) - 1)
        + INPUT_TOKEN_TEMPLATE_OVERHEAD
    )
    return min(context_window, max(1, estimate))


def prepare_managed_vision_request(
    messages, tools=None, *, allow_prompt_cache_breakpoint: bool = False
):
    """Validate final payload, preserving every message and native tool field.

    Count serialized non-image bytes and a fixed per-image allowance. Do not
    tokenize base64, and do not silently drop history to fit this estimate.
    """
    normalized = normalise_managed_for_chat(
        messages, allow_prompt_cache_breakpoint=allow_prompt_cache_breakpoint
    )
    estimate = (
        _json_bytes({"messages": [], "tools": tools or []})
        + sum(map(message_size, normalized))
        + max(0, len(normalized) - 1)
    )
    if estimate > MAX_ESTIMATED_INPUT_TOKENS:
        raise ManagedVisionTooLong(TOO_LONG)
    return normalized
