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
    assert _names(extended) == ["lookup", "terminal", "file_editor"]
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
    assert _names(extended) == ["terminal", "file_editor"]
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


class _Storage:
    """The Files service's storage: the stored file's row and its bytes on the share."""

    def __init__(self, payload: bytes, *, row=True, broken=False):
        self.payload, self.row, self.broken = payload, row, broken
        self.downloads: list = []

    def query(self, model):
        found = SimpleNamespace(storage_path="tenant/file_1") if self.row else None
        return SimpleNamespace(
            filter=lambda *conditions: SimpleNamespace(first=lambda: found)
        )

    def download_file(self, remote_path, local_path):
        self.downloads.append(remote_path)
        if self.broken:
            raise Exception("Failed to download file: share unreachable")
        with open(local_path, "wb") as sink:
            sink.write(self.payload)


def test_an_archive_is_fetched_to_a_file_on_disk(tmp_path):
    storage = _Storage(b"x" * 100)
    destination = tmp_path / "archive"

    coding_workspaces.fetch_archive(storage, storage, "file_1", destination, limit=100)

    assert destination.read_bytes() == b"x" * 100
    assert storage.downloads == ["tenant/file_1"]


@pytest.mark.parametrize(
    ("storage", "expected"),
    [
        (_Storage(b"x" * 101), (413, coding_workspaces.TEXT_TOO_LARGE)),
        (_Storage(b"", row=False), (404, "File storage record not found")),
        (_Storage(b"", broken=True), (500, coding_workspaces.TEXT_FILE_UNREADABLE)),
    ],
    ids=["larger than its record said", "no storage row", "an unreadable share"],
)
def test_an_archive_that_cannot_be_fetched_whole_is_refused(
    tmp_path, storage, expected
):
    with pytest.raises(coding_workspaces.WorkspaceFailure) as refused:
        coding_workspaces.fetch_archive(
            storage, storage, "file_1", tmp_path / "archive", limit=100
        )
    assert (refused.value.status_code, refused.value.text) == expected


def test_the_import_route_streams_the_archive_from_disk(monkeypatch):
    # the module itself: the package exports its router under the same name
    routes = importlib.import_module("src.api.entities_api.routers.workspaces_router")

    storage = _Storage(b"PK" + b"z" * 3_000_000)
    sent: list = []

    class _Files:
        def __init__(self, db):
            self.samba_client = storage

        def get_file_by_id(self, file_id, *, user_id):
            return {"id": file_id, "bytes": len(storage.payload)}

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
    monkeypatch.setattr(routes, "_answer", lambda found, binding: found)
    monkeypatch.setattr(coding_workspaces, "import_archive", import_archive)

    answer = routes.put_workspace(
        "thread_1",
        routes.WorkspacePut(source_file_id="file_1"),
        db=storage,
        auth_key=SimpleNamespace(user_id="user_1"),
    )

    assert answer == {"thread_id": "thread_1", "state": "ready"}
    assert sent == [(True, storage.payload)]
