import asyncio
import base64
from io import BytesIO
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException
from PIL import Image

from src.api.entities_api.clients import managed_vision
from src.api.entities_api.services import native_execution_service as native
from src.api.entities_api.services.message_service import (
    MessageService,
    _detect_mime_from_b64,
)


def encoded_image(fmt="PNG", size=(8, 8)):
    buf = BytesIO()
    Image.new("RGB", size, "red").save(buf, format=fmt)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def image_message(uri):
    return {"role": "user", "content": [{"type": "image", "image": uri}]}


@pytest.mark.parametrize("fmt,mime", [("PNG", "image/png"), ("JPEG", "image/jpeg")])
def test_valid_image_and_normalization(fmt, mime):
    b64 = encoded_image(fmt)
    assert _detect_mime_from_b64(b64) == mime
    uri = f"data:{mime};base64,{b64}"
    message = image_message(uri)
    tool = {"role": "tool", "content": "7", "tool_call_id": "call_1"}
    actual = managed_vision.normalise_managed_for_chat([message, tool])
    assert actual == [
        {"role": "user", "content": [{"type": "image_url", "image_url": {"url": uri}}]},
        tool,
    ]
    assert message["content"][0]["type"] == "image"


@pytest.mark.parametrize("payload", ["", "!!!", "aGVsbG8=", "iVBORw0KGgo=!!!"])
def test_mime_no_fallback(payload):
    with pytest.raises(ValueError):
        _detect_mime_from_b64(payload)


@pytest.mark.parametrize(
    "uri",
    [
        "http://127.0.0.1/image.png",
        "https://example.invalid/image.png",
        "file:///etc/passwd",
        "data:image/svg+xml;base64,PHN2Zz4=",
        "data:image/png;base64,!!!",
        "data:image/png;base64,iVBORw0KGgo=",
    ],
)
def test_invalid_or_remote_image_rejected(uri):
    with pytest.raises(ValueError):
        managed_vision.normalise_managed_for_chat([image_message(uri)])


def test_mime_mismatch():
    with pytest.raises(ValueError):
        managed_vision.normalise_managed_for_chat(
            [image_message("data:image/jpeg;base64," + encoded_image())]
        )


def test_image_limits(monkeypatch):
    msg = image_message("data:image/png;base64," + encoded_image())
    monkeypatch.setattr(managed_vision, "MAX_IMAGES", 1)
    with pytest.raises(ValueError, match="Too many"):
        managed_vision.normalise_managed_for_chat([msg, msg])
    monkeypatch.setattr(managed_vision, "MAX_PIXELS", 32)
    with pytest.raises(ValueError):
        managed_vision.normalise_managed_for_chat([msg])
    monkeypatch.setattr(managed_vision, "MAX_PIXELS", 100)
    monkeypatch.setattr(managed_vision, "MAX_TOTAL_BYTES", 1)
    with pytest.raises(ValueError, match="context exceeds"):
        managed_vision.normalise_managed_for_chat([msg])
    monkeypatch.setattr(managed_vision, "MAX_IMAGE_BYTES", 1)
    with pytest.raises(ValueError, match="byte limit"):
        managed_vision.normalise_managed_for_chat([msg])


def test_unknown_block_rejected():
    with pytest.raises(ValueError):
        managed_vision.normalise_managed_for_chat(
            [{"role": "user", "content": [{"type": "unknown"}]}]
        )


@pytest.mark.parametrize(
    "case", ["foreign", "missing_id", "missing_bytes", "bad_bytes", "missing_owner"]
)
def test_strict_hydration_fails_without_unscoped_read(monkeypatch, case):
    from src.api.entities_api.services import file_service

    service = MessageService.__new__(MessageService)
    owned = Mock(return_value=case != "foreign")
    monkeypatch.setattr(service, "_owned_attachment_exists", owned)
    store = Mock()
    store.get_file_as_base64.return_value = None if case == "missing_bytes" else "!!!"
    monkeypatch.setattr(file_service, "FileService", Mock(return_value=store))
    refs = [{"type": "image", "file_id": None if case == "missing_id" else "file_1"}]
    with pytest.raises(HTTPException) as exc:
        service._hydrate_attachments(
            object(),
            "text",
            refs,
            user_id=None if case == "missing_owner" else "owner",
            strict_images=True,
        )
    assert exc.value.status_code == 422
    store.get_file_as_base64_internal.assert_not_called()
    if case in ("foreign", "missing_id", "missing_owner"):
        store.get_file_as_base64.assert_not_called()


def test_legacy_adapter_requires_owner_and_uses_shared_hydrator(monkeypatch):
    service = native.NativeExecutionService.__new__(native.NativeExecutionService)
    service.message_svc = Mock()
    service.message_svc._hydrate_attachments.return_value = [
        {"type": "text", "text": "x"}
    ]
    session = MagicMock()
    monkeypatch.setattr(native, "SessionLocal", Mock(return_value=session))

    async def tracked(fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(native, "run_tracked_sync", tracked)
    msgs = [
        {
            "role": "user",
            "content": "x",
            "attachments": [{"type": "image", "file_id": "f"}],
        }
    ]
    with pytest.raises(HTTPException):
        asyncio.run(service.hydrate_messages(msgs))
    service.message_svc._hydrate_attachments.assert_not_called()
    result = asyncio.run(service.hydrate_messages(msgs, owner_id="owner"))
    assert result == [{"role": "user", "content": [{"type": "text", "text": "x"}]}]
    service.message_svc._hydrate_attachments.assert_called_once_with(
        session.__enter__.return_value,
        "x",
        msgs[0]["attachments"],
        user_id="owner",
        strict_images=True,
    )
    assert "attachments" in msgs[0]


def test_hydration_success_and_legacy_invalid_fallback(monkeypatch):
    from src.api.entities_api.services import file_service

    service = MessageService.__new__(MessageService)
    monkeypatch.setattr(service, "_owned_attachment_exists", Mock(return_value=True))
    store = Mock()
    b64 = encoded_image()
    store.get_file_as_base64.return_value = b64
    monkeypatch.setattr(file_service, "FileService", Mock(return_value=store))
    refs = [{"type": "image", "file_id": "file_1"}]
    result = service._hydrate_attachments(
        object(), "text", refs, user_id="owner", strict_images=True
    )
    assert result == [
        {"type": "text", "text": "text"},
        {"type": "image", "image": "data:image/png;base64," + b64},
    ]
    store.get_file_as_base64.assert_called_once_with(
        "file_1", user_id="owner", max_bytes=managed_vision.MAX_IMAGE_BYTES
    )
    store.get_file_as_base64.return_value = "not-an-image"
    assert (
        service._hydrate_attachments(object(), "text", refs, user_id="owner") == "text"
    )


def test_already_normalized_remote_url_rejected():
    with pytest.raises(ValueError):
        managed_vision.normalise_managed_for_chat(
            [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": "https://example.invalid/x"},
                        }
                    ],
                }
            ]
        )
