"""Core's parts of the coding tool that the invariant suite does not drive (spec 016, phase 2a).

The rules themselves (who is offered the tool, admission, the record, the frames) are proved in
``tests/invariants/test_coding_agent.py``. These tests cover the helpers around them: the
completion budget of a coding Run (FR-021), the system message's tool list, the environment
names, the call token, the workspace client's fixed texts and the read-only audit of names.
"""

from __future__ import annotations

import importlib
import json
import time
from types import SimpleNamespace

import httpx
import jwt
import pytest
from sandbox.services.coding.service import CodingService

from src.api.entities_api.clients.bedrock_models import MODELS
from src.api.entities_api.daemons import coding_tool_names_audit as audit
from src.api.entities_api.orchestration.mixins.coding_mixin import CodingMixin
from src.api.entities_api.services import coding_tool, coding_workspaces
from src.api.entities_api.services.model_limits import LOCAL_DEFAULT_COMPLETION_CAP

# --- the completion budget of a coding Run (FR-021) -----------------------------------------


def test_a_managed_model_gets_its_registered_completion_cap():
    name, spec = sorted(MODELS.items())[0]
    assert coding_tool.completion_cap(name) == spec.completion_cap
    assert coding_tool.completion_cap(f"bedrock/{name}") == spec.completion_cap


def test_a_local_model_gets_its_listed_cap_or_the_local_default(monkeypatch):
    monkeypatch.setenv(
        "MODEL_LIMITS",
        json.dumps({"vllm/coder": {"max_completion_tokens": 8192}}),
    )
    assert coding_tool.completion_cap("vllm/coder") == 8192
    assert coding_tool.completion_cap("ollama/other") == LOCAL_DEFAULT_COMPLETION_CAP


@pytest.mark.parametrize("model", [None, "", "  ", "together-ai/some-model", 7])
def test_any_other_model_leaves_the_maximum_to_the_provider(model):
    assert coding_tool.completion_cap(model) is None


class _Worker(CodingMixin):
    def __init__(self, configured, coding):
        self.assistant_config = {"max_tokens": configured}
        self._coding = coding


def test_the_assistants_own_maximum_wins_and_auto_means_the_cap_only_for_coding():
    name, spec = sorted(MODELS.items())[0]
    coding = {"mode": "build", "environment": "standard"}
    assert _Worker(2048, coding)._completion_budget(name) == 2048
    assert _Worker(None, coding)._completion_budget(name) == spec.completion_cap
    assert _Worker(None, None)._completion_budget(name) is None


# --- what the model is offered ----------------------------------------------------------------


def _names(message: str) -> list[str]:
    listed = json.loads(message.rsplit("tools:\n", 1)[1].splitlines()[0])
    return [tool["function"]["name"] for tool in listed]


def test_the_definitions_join_the_tool_list_in_place_of_a_function_of_the_same_name():
    own = {"type": "function", "function": {"name": "terminal", "parameters": {}}}
    other = {"type": "function", "function": {"name": "lookup", "parameters": {}}}
    content = "You help.\n\n### AVAILABLE TOOLS\n\ntools:\n" + json.dumps([own, other])
    extended = coding_tool.extend_system_message(content, {"mode": "plan"})
    assert _names(extended) == [
        "lookup",
        "terminal",
        "file_editor",
        "invoke_skill",
        "task_tracker",
    ]
    # the instruction block goes before the heading of the tool list
    assert extended.index("### CODING WORKSPACE") < extended.index(
        "### AVAILABLE TOOLS"
    )
    assert "plan mode" in extended
    listed = json.loads(extended.rsplit("tools:\n", 1)[1])
    editor = next(t for t in listed if t["function"]["name"] == "file_editor")
    assert editor["function"]["parameters"]["properties"]["command"]["enum"] == ["view"]


def test_a_message_without_a_tool_list_gets_one():
    extended = coding_tool.extend_system_message("Be brief.", {"mode": "build"})
    assert extended.startswith("Be brief.\n\n### CODING WORKSPACE")
    assert _names(extended) == [
        "terminal",
        "file_editor",
        "invoke_skill",
        "task_tracker",
    ]
    assert "build mode" in extended


def test_the_environment_names_are_the_operators_or_the_standard_one():
    assert coding_tool.environment_names({}) == {"standard"}
    listed = {"CODING_ENVIRONMENTS": json.dumps({"standard": {}, "gpu": {}})}
    assert coding_tool.environment_names(listed) == {"standard", "gpu"}
    for broken in ("{", "[1]", "7"):
        assert coding_tool.environment_names({"CODING_ENVIRONMENTS": broken}) == set()


def test_a_deployment_that_names_no_environment_offers_the_coding_tool_to_nobody():
    environ = {"CODING_ENVIRONMENTS": "{}"}
    refusal = coding_tool.declaration_refusal(
        [{"type": "coding", "mode": "plan"}],
        agent_mode=True,
        environ=environ,
        owner_id="user_1",
    )
    assert refusal == coding_tool.TEXT_ENVIRONMENT
    # and for an Assistant that declared it before, the sandbox opens no session
    isolating = SimpleNamespace(tenant_isolated=True, host_isolated=True)
    service = CodingService.from_env(environ, isolating)
    assert not service.ready
    assert service.status()["reason"] == "no coding environment is usable"


# --- the token of one call --------------------------------------------------------------------


def test_a_call_token_names_the_run_its_attempt_and_the_action_for_a_minute(
    monkeypatch,
):
    monkeypatch.setenv("SANDBOX_AUTH_SECRET", "unit-secret")
    token = coding_tool.mint_token(run_id="r1", attempt_id="ep1", action_id="act1")
    claims = jwt.decode(token, "unit-secret", algorithms=["HS256"])
    assert claims["sub"] == "run_r1"
    assert (claims["type"], claims["scopes"]) == ("coding", ["coding"])
    assert (claims["attempt_id"], claims["action_id"]) == ("ep1", "act1")
    assert claims["exp"] - claims["iat"] == coding_tool.TOKEN_SECONDS
    assert abs(claims["iat"] - time.time()) < 5


def test_no_token_without_the_secret(monkeypatch):
    monkeypatch.delenv("SANDBOX_AUTH_SECRET", raising=False)
    with pytest.raises(RuntimeError):
        coding_tool.mint_token(run_id="r1", attempt_id="ep1", action_id="act1")


@pytest.mark.parametrize(
    "raw, expected",
    [(None, 30_000), ("", 30_000), ("500", 500), ("0", 30_000), ("ten", 30_000)],
)
def test_the_clients_output_cap_follows_the_sandboxs_setting(raw, expected):
    environ = {} if raw is None else {"CODING_MAX_OUTPUT_CHARS": raw}
    assert coding_tool.max_output_chars(environ) == expected


def test_closing_sessions_without_a_sandbox_configured_sends_nothing(monkeypatch):
    monkeypatch.delenv("SANDBOX_SERVER_URL", raising=False)
    sent = []
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: sent.append(a))
    coding_tool._post_close("r1", "run_ended", None)
    assert sent == []


# --- the workspace client ---------------------------------------------------------------------


def test_the_workspace_limit_is_the_sandboxs_setting():
    assert (
        coding_workspaces.workspace_limit({})
        == coding_workspaces.DEFAULT_WORKSPACE_BYTES
    )
    assert coding_workspaces.workspace_limit({"CODING_WORKSPACE_BYTES": "1024"}) == 1024
    for broken in ("0", "-1", "1e9", "big"):
        assert (
            coding_workspaces.workspace_limit({"CODING_WORKSPACE_BYTES": broken})
            == coding_workspaces.DEFAULT_WORKSPACE_BYTES
        )


@pytest.mark.parametrize(
    "status, detail, expected",
    [
        (404, "missing", (404, coding_workspaces.TEXT_MISSING)),
        (409, "busy", (409, coding_workspaces.TEXT_BUSY)),
        (413, "too_large", (413, coding_workspaces.TEXT_TOO_LARGE)),
        (
            422,
            "link_outside",
            (422, coding_workspaces.TEXT_IMPORT["link_outside"]),
        ),
        (422, "/srv/secret/path", (503, coding_workspaces.TEXT_UNAVAILABLE)),
        (500, "Traceback ...", (503, coding_workspaces.TEXT_UNAVAILABLE)),
    ],
)
def test_every_answer_of_the_sandbox_becomes_a_fixed_text(status, detail, expected):
    failure = coding_workspaces._failure(
        httpx.Response(status, json={"detail": detail})
    )
    assert (failure.status_code, failure.text) == expected


def test_a_body_that_is_not_json_is_unavailable():
    failure = coding_workspaces._failure(httpx.Response(502, text="<html>"))
    assert (failure.status_code, failure.text) == (
        503,
        coding_workspaces.TEXT_UNAVAILABLE,
    )


def test_without_the_sandbox_configured_the_workspaces_are_unavailable(monkeypatch):
    monkeypatch.delenv("SANDBOX_SERVER_URL", raising=False)
    with pytest.raises(coding_workspaces.WorkspaceFailure) as refused:
        coding_workspaces.status("user_1", "thread_1")
    assert (refused.value.status_code, refused.value.text) == (
        503,
        coding_workspaces.TEXT_UNAVAILABLE,
    )


def test_a_workspace_status_keeps_only_its_listed_fields(monkeypatch):
    body = {"thread_id": "thread_1", "state": "ready", "bytes": 3, "path": "/srv/x"}
    monkeypatch.setattr(
        coding_workspaces,
        "_post",
        lambda *a, **k: SimpleNamespace(json=lambda: body),
    )
    found = coding_workspaces.status("user_1", "thread_1")
    assert set(found) == set(coding_workspaces.STATUS_FIELDS)
    assert found["state"] == "ready" and "path" not in found


def test_a_workspace_the_sandbox_does_not_have_is_none(monkeypatch):
    def missing(*args, **kwargs):
        raise coding_workspaces.WorkspaceFailure(404, coding_workspaces.TEXT_MISSING)

    monkeypatch.setattr(coding_workspaces, "_post", missing)
    assert coding_workspaces.status("user_1", "thread_1") is None


# --- the read-only audit of the names (T026) ------------------------------------------------


def _function(name):
    return {"type": "function", "function": {"name": name, "description": "secret"}}


def test_the_audit_finds_the_names_the_coding_tool_takes():
    tools = [_function("terminal"), _function("lookup"), _function("file_editor")]
    assert audit.function_names(tools) == ["terminal", "file_editor"]
    assert audit.function_names([_function("terminal"), _function("terminal")]) == [
        "terminal"
    ]
    assert audit.function_names("not a list") == []
    assert audit._declares_coding([{"type": "coding", "mode": "plan"}])
    assert not audit._declares_coding(tools)


def test_the_audit_prints_ids_and_names_only(monkeypatch, capsys):
    found = [
        audit.Finding("function", "asst_1", "user_1", "terminal", False),
        audit.Finding("soft_deleted", "asst_2", None, "file_editor", True),
    ]
    monkeypatch.setattr(audit, "scan", lambda db, batch_size: found)

    class _Session:
        def __enter__(self):
            return object()

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(audit, "SessionLocal", _Session)
    assert audit.main([]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert printed[0] == "MODE: READ ONLY"
    assert printed[1] == "FINDINGS: 2"
    assert printed[2] == (
        "FINDING kind=function assistant=asst_1 owner=user_1 name=terminal "
        "declares_coding=no"
    )
    assert printed[-1] == "READ ONLY COMPLETE - NO CHANGES"
    assert "secret" not in "\n".join(printed)


# --- an imported archive goes through a file on Core's disk, never through memory (T056) ---------


class _Records:
    """The database's one live file and storage record for fetch_archive unit tests."""

    def __init__(self, system="local", *, row=True, file_exists=True):
        self.file_row = (
            SimpleNamespace(id="file_1", user_id="user_1", deleted_at=None)
            if file_exists
            else None
        )
        self.found = (
            SimpleNamespace(storage_path="file_1_project.zip", storage_system=system)
            if row
            else None
        )

    def query(self, model):
        target = self.file_row if model.__name__ == "File" else self.found
        return SimpleNamespace(
            filter=lambda *conditions: SimpleNamespace(first=lambda: target)
        )


@pytest.fixture
def stored(monkeypatch, tmp_path):
    """Where the archive lies: a directory of this disk, read by the Files service's own code."""
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("STORAGE_LOCAL_ROOT", str(tmp_path / "store"))
    (tmp_path / "store").mkdir()
    return tmp_path / "store" / "file_1_project.zip"


def test_an_archive_is_fetched_to_a_file_on_disk(stored, tmp_path):
    stored.write_bytes(b"x" * 100)
    destination = tmp_path / "archive"

    coding_workspaces.fetch_archive(
        _Records(), "file_1", destination, limit=100, owner_id="user_1"
    )

    assert destination.read_bytes() == b"x" * 100


@pytest.mark.parametrize("writes_to", ["local", "s3", "samba"])
@pytest.mark.parametrize("recorded", ["local", "s3", "samba"])
def test_an_archive_is_read_from_the_storage_that_its_record_names(
    monkeypatch, tmp_path, recorded, writes_to
):
    """A deployment that moves to another storage keeps the files it has where they are."""
    factory = importlib.import_module("projectdavid_services.storage.factory")
    used: list = []

    def storage(name):
        class _Backend:
            def __init__(self, *args, **kwargs):
                pass

            def download_to_path(self, key, local_path):
                used.append((name, key))
                with open(local_path, "wb") as sink:
                    sink.write(name.encode())

            def close(self):
                used.append((name, "closed"))

        return _Backend

    for name, kind in (
        ("local", "LocalStorageBackend"),
        ("s3", "S3StorageBackend"),
        ("samba", "SambaStorageBackend"),
    ):
        monkeypatch.setattr(factory, kind, storage(name))
    for name, value in (
        ("STORAGE_BACKEND", writes_to),
        ("STORAGE_LOCAL_ROOT", str(tmp_path / "store")),
        ("STORAGE_S3_BUCKET", "a-bucket"),
        ("STORAGE_S3_REGION", "eu-west-1"),
        ("SMBCLIENT_SERVER", "files.invalid"),
        ("SMBCLIENT_SHARE", "share"),
        ("SMBCLIENT_USERNAME", "core"),
        ("SMBCLIENT_PASSWORD", "unused"),
    ):
        monkeypatch.setenv(name, value)
    destination = tmp_path / "archive"

    coding_workspaces.fetch_archive(
        _Records(recorded), "file_1", destination, limit=100, owner_id="user_1"
    )

    assert destination.read_bytes() == recorded.encode()
    assert used == [(recorded, "file_1_project.zip"), (recorded, "closed")]


@pytest.mark.parametrize(
    ("payload", "records", "expected"),
    [
        (b"x" * 101, _Records(), (413, coding_workspaces.TEXT_TOO_LARGE)),
        (b"x", _Records(row=False), (404, "File storage record not found")),
        (None, _Records(), (500, coding_workspaces.TEXT_FILE_UNREADABLE)),
        (b"x", _Records("tape"), (500, coding_workspaces.TEXT_FILE_UNREADABLE)),
    ],
    ids=[
        "larger than its record said",
        "no storage row",
        "no bytes where the record says",
        "a storage that this version does not know",
    ],
)
def test_an_archive_that_cannot_be_fetched_whole_is_refused(
    stored, tmp_path, payload, records, expected
):
    if payload is not None:
        stored.write_bytes(payload)
    with pytest.raises(coding_workspaces.WorkspaceFailure) as refused:
        coding_workspaces.fetch_archive(
            records, "file_1", tmp_path / "archive", limit=100, owner_id="user_1"
        )
    assert (refused.value.status_code, refused.value.text) == expected


def test_the_import_route_streams_the_archive_from_disk(monkeypatch, stored):
    # the module itself: the package exports its router under the same name
    routes = importlib.import_module("src.api.entities_api.routers.workspaces_router")

    payload = b"PK" + b"z" * 3_000_000
    stored.write_bytes(payload)
    sent: list = []

    class _Files:
        def __init__(self, db):
            pass

        def get_file_by_id(self, file_id, *, user_id):
            return {"id": file_id, "bytes": len(payload)}

        def get_file_as_object(self, *args, **kwargs):
            raise AssertionError("the archive was read into memory")

    def import_archive(owner_id, thread_id, archive):
        # a file on disk, read in chunks as the client sends it
        sent.append(
            (archive.fileno() >= 0, b"".join(coding_workspaces._chunks(archive)))
        )
        return {"thread_id": thread_id, "state": "ready"}

    monkeypatch.setattr(routes, "FileService", _Files)
    monkeypatch.setattr(routes, "_owned_thread", lambda db, thread_id, owner_id: None)
    monkeypatch.setattr(routes, "_unbind", lambda db, thread_id: None)
    monkeypatch.setattr(routes, "_outlived", lambda db, owner_id, thread_id: None)
    monkeypatch.setattr(routes, "_answer", lambda found, binding: found)
    monkeypatch.setattr(coding_workspaces, "import_archive", import_archive)

    answer = routes.put_workspace(
        "thread_1",
        routes.WorkspacePut(source_file_id="file_1"),
        db=_Records(),
        auth_key=SimpleNamespace(user_id="user_1"),
    )

    assert answer == {"thread_id": "thread_1", "state": "ready"}
    assert sent == [(True, payload)]
