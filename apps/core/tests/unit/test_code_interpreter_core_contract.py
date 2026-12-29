"""Regression checks for Run admission and interpreter completion without inference."""

import asyncio
import importlib
import json
import os
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import jwt
import pytest
from fastapi import HTTPException

# The routers package also exports an APIRouter with this name. Import the
# actual module rather than patching the package's router object.
auth = importlib.import_module("src.api.entities_api.routers.sandbox_auth_router")
mixin = importlib.import_module(
    "src.api.entities_api.orchestration.mixins.code_interpreter_mixin"
)

SECRET = "test-only-hs256-secret-not-for-production"


def test_run_admission_preserves_action_provenance():
    db = MagicMock()
    db.get.side_effect = lambda model, key: {
        (auth.Run, "run_1"): SimpleNamespace(user_id="owner_a", status="in_progress"),
        (auth.User, "admin"): SimpleNamespace(is_admin=True),
    }.get((model, key))
    fresh = MagicMock()
    fresh.get.return_value = SimpleNamespace(id="owner_a")
    factory = MagicMock()
    factory.return_value.__enter__.return_value = fresh
    now = int(time.time())
    claims = {
        "sub": "run_run_1",
        "scopes": ["execution"],
        "action_id": "action_1",
        "iat": now,
        "exp": now + 60,
    }
    token = jwt.encode(claims, SECRET, algorithm="HS256")
    request = auth.SandboxAdmissionRequest(token=token, mode="execute")
    admin = SimpleNamespace(user_id="admin")
    with (
        patch.dict(os.environ, {"SANDBOX_AUTH_SECRET": SECRET}),
        patch.object(auth, "SessionLocal", factory),
        patch.object(auth, "erasure_state", return_value=None),
        patch.object(auth, "track_authenticated_request"),
        patch.object(auth, "validate_artifact_execution") as validate,
        patch.object(auth, "mint_artifact_upload_token", return_value="cap") as mint,
    ):
        result = auth.admit_sandbox_session(request, db, admin)
        assert result == {
            "owner_id": "owner_a",
            "run_id": "run_1",
            "artifact_upload_token": "cap",
        }
        execution = auth.ArtifactExecution("owner_a", "run_1", "action_1")
        validate.assert_called_once_with(db, execution)
        mint.assert_called_once_with(execution)
        direct = jwt.encode(
            {
                "sub": "owner_a",
                "type": "sandbox_access",
                "iat": now,
                "exp": now + 60,
            },
            SECRET,
            algorithm="HS256",
        )
        direct_request = auth.SandboxAdmissionRequest(token=direct, mode="execute")
        with pytest.raises(HTTPException) as refused:
            auth.admit_sandbox_session(direct_request, db, admin)
        assert refused.value.status_code == 403
        # A failed provenance check must not mint an owner-only capability.
        validate.side_effect = HTTPException(status_code=403)
        with pytest.raises(HTTPException) as exc:
            auth.admit_sandbox_session(request, db, admin)
        assert exc.value.status_code == 403
        assert mint.call_count == 1


async def _run_mixin(frames, *, abort=False):
    service = mixin.CodeInterpreterMixin()
    native = SimpleNamespace(
        create_action=AsyncMock(return_value=SimpleNamespace(id="action_1")),
        submit_tool_output=AsyncMock(),
        update_action_status=AsyncMock(),
    )
    service._native_exec = native
    seen = []

    def stream(code, token):
        seen.append(jwt.decode(token, SECRET, algorithms=["HS256"]))
        for frame in frames:
            yield json.dumps(frame)
        if abort:
            raise RuntimeError("mock transport interruption")

    service.code_execution_client = SimpleNamespace(stream_output=stream)

    async def sync(fn, *args):
        return fn(*args)

    artifact = {
        "type": "code_interpreter_file",
        "file_id": "file_1",
        "filename": "essay.docx",
    }
    with (
        patch.dict(os.environ, {"SANDBOX_AUTH_SECRET": SECRET}),
        patch.object(mixin, "run_tracked_sync", sync),
        patch.object(
            service, "_resolve_registered_artifact", return_value=artifact
        ) as resolve,
    ):
        events = [
            json.loads(event)
            async for event in service.handle_code_interpreter_action(
                "thread_1",
                "run_1",
                "assistant_1",
                {"code": "print('hello')"},
                tool_call_id="call_1",
            )
        ]
        assert seen[0]["sub"] == "run_run_1"
        assert seen[0]["action_id"] == "action_1"
        return (
            native.submit_tool_output.call_args.kwargs,
            events,
            resolve.call_args_list,
        )


def test_interpreter_completion_and_artifact_contract():
    async def scenario():
        result, events, calls = await _run_mixin(
            [
                {"type": "hot_code_output", "content": "Error: literal stdout\\n"},
                {
                    "type": "status",
                    "content": "complete",
                    "uploaded_files": [{"id": "file_1", "filename": "essay.docx"}],
                },
            ]
        )
        assert not result["is_error"]
        assert "Error: literal stdout\\n" in result["content"]
        assert len(calls) == 1 and calls[0].args == ("run_1", "action_1", "file_1")
        assert any(e.get("chunk", {}).get("file_id") == "file_1" for e in events)
        result, _, _ = await _run_mixin([], abort=True)
        assert result["is_error"] and "Do not automatically retry" in result["content"]
        result, _, _ = await _run_mixin([])
        assert result["is_error"] and "Do not automatically retry" in result["content"]
        result, _, _ = await _run_mixin(
            [{"type": "status", "content": "complete", "uploaded_files": []}]
        )
        assert not result["is_error"]
        result, _, _ = await _run_mixin(
            [{"type": "error", "content": "Python execution exited with status 1."}],
            abort=True,
        )
        assert result["is_error"]
        assert "Python execution exited with status 1." in result["content"]

    asyncio.run(scenario())
