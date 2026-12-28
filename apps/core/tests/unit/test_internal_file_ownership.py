"""Unit test verifying NativeExecutionService internal file read requires user_id."""

from __future__ import annotations

import asyncio

from src.api.entities_api.services.native_execution_service import (
    NativeExecutionService,
)


def test_native_execution_internal_file_read_requires_owner(monkeypatch):
    service = NativeExecutionService.__new__(NativeExecutionService)
    assert service.get_file_as_base64_internal_sync("file_owner", user_id="") is None
    assert service.get_file_as_base64_internal_sync("file_owner", user_id="   ") is None
    assert (
        asyncio.run(service.get_file_as_base64_internal("file_owner", user_id=""))
        is None
    )

    captured = []

    class FakeFileService:
        def __init__(self, db):
            pass

        def get_file_as_base64_internal(self, file_id, *, user_id):
            captured.append((file_id, user_id))
            return "b2s="

    class DummySession:
        def __enter__(self):
            return object()

        def __exit__(self, *_):
            return False

    import src.api.entities_api.services.file_service as file_svc_mod
    import src.api.entities_api.services.native_execution_service as nes_mod

    monkeypatch.setattr(nes_mod, "SessionLocal", DummySession)
    monkeypatch.setattr(file_svc_mod, "FileService", FakeFileService)

    assert (
        service.get_file_as_base64_internal_sync("file_owner", user_id="owner")
        == "b2s="
    )
    assert captured == [("file_owner", "owner")]
