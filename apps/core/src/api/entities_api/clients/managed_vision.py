"""Fail-closed normalization for commissioned managed vision models.

Local commissioning limits, not advertised provider limits. Call after context
truncation and before financial admission or provider dispatch. No URL fetching.
"""

import base64
import binascii
import json
from io import BytesIO

from .bedrock_models import valid_prompt_cache_breakpoint

MAX_IMAGES = 4
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 16_000_000
MAX_DIMENSION = 8192
_FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG"}


def _validated_image(uri):
    if not isinstance(uri, str):
        raise ValueError("Invalid image data URI")
    prefix, sep, payload = uri.partition(",")
    mime = prefix.removeprefix("data:").removesuffix(";base64")
    if not sep or mime not in _FORMATS or prefix != f"data:{mime};base64":
        raise ValueError("Managed vision requires a PNG or JPEG data URI")
    if not payload or len(payload) > 4 * ((MAX_IMAGE_BYTES + 2) // 3):
        raise ValueError("Image exceeds byte limit or is empty")
    try:
        raw = base64.b64decode(payload, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("Invalid image encoding") from None
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("Image exceeds byte limit or is empty")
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
                raise ValueError("Image dimensions or frame count exceed limits")
            image.verify()
        # verify() alone does not decode every image format completely.
        with Image.open(BytesIO(raw), formats=[_FORMATS[mime]]) as image:
            image.load()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise ValueError("Invalid or unsupported image data") from None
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
                raise ValueError("Invalid multimodal block")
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
                raise ValueError("Unsupported text block fields")
            if message.get("role") != "user" or kind not in ("image", "image_url"):
                raise ValueError("Unsupported multimodal block")
            if kind == "image":
                uri = block.get("image")
            else:
                source = block.get("image_url")
                if not isinstance(source, dict) or set(source) != {"url"}:
                    raise ValueError("Invalid image URL block")
                uri = source["url"]
            count += 1
            if count > MAX_IMAGES:
                raise ValueError("Too many images in context")
            total_bytes += _validated_image(uri)
            if total_bytes > MAX_TOTAL_BYTES:
                raise ValueError("Image context exceeds byte limit")
            blocks.append({"type": "image_url", "image_url": {"url": uri}})
        if not blocks:
            raise ValueError("Empty multimodal content")
        result.append({**message, "content": blocks})
    return result


# Conservative local admission policy. These are not AWS tokenizer guarantees.
# Public activation requires independent verification of the financial ceiling.
MAX_ESTIMATED_INPUT_TOKENS = 131_072
ESTIMATED_TOKENS_PER_IMAGE = 16_384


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
    skeleton = []
    count = 0
    for message in normalized:
        content = message.get("content")
        if isinstance(content, list):
            blocks = []
            for block in content:
                if block["type"] == "image_url":
                    count += 1
                    blocks.append({"type": "image_url", "image_url": {"url": ""}})
                else:
                    blocks.append(block)
            skeleton.append({**message, "content": blocks})
        else:
            skeleton.append(message)
    estimate = (
        len(
            json.dumps(
                {"messages": skeleton, "tools": tools or []},
                ensure_ascii=True,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        + count * ESTIMATED_TOKENS_PER_IMAGE
    )
    if estimate > MAX_ESTIMATED_INPUT_TOKENS:
        raise ValueError("Managed vision context exceeds local budget")
    return normalized
