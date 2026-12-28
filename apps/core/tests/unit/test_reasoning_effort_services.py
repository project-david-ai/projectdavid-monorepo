"""Unit tests for reasoning_effort validation and service/router integration."""

import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from projectdavid_common.schemas.assistants_schema import (
    AssistantCreate,
    AssistantUpdate,
)
from projectdavid_common.schemas.enums import ReasoningEffort
from projectdavid_common.schemas.runs_schema import RunCreate

from src.api.entities_api.clients.bedrock_models import validate_reasoning_effort
from src.api.entities_api.services import assistants_service as assistants_mod
from src.api.entities_api.services import runs_service as runs_mod
from src.api.entities_api.services.assistants_service import AssistantService
from src.api.entities_api.services.runs_service import RunService


@pytest.fixture(autouse=True)
def _no_erasure_fence(monkeypatch):
    """The sessions here are doubles; the fence has its own proofs (INV-IAM-04)."""
    monkeypatch.setattr(assistants_mod, "fence_write", lambda *args, **kwargs: None)


class _FakeDB:
    def __init__(self, *, assistant=None, thread=None, existing_assistant=None):
        self.assistant = assistant
        self.thread = thread
        self.existing_assistant = existing_assistant
        self.added = []
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def query(self, model):
        name = getattr(model, "__name__", "")
        db = self

        class _Query:
            def filter(self, *args, **kwargs):
                return self

            def first(self):
                if name == "Assistant":
                    return (
                        db.existing_assistant
                        if db.existing_assistant is not None
                        else db.assistant
                    )
                if name == "Thread":
                    return db.thread
                return None

            def all(self):
                return []

        return _Query()

    def add(self, obj):
        from sqlalchemy.sql.elements import Null

        # Real SQL sessions persist sqlalchemy.null() as SQL NULL (Python None).
        if isinstance(getattr(obj, "max_tokens", None), Null):
            obj.max_tokens = None
        self.added.append(obj)

    def commit(self):
        self.committed = True

    def refresh(self, obj):
        return None


@pytest.mark.parametrize("effort", ["none", "low", "medium", "high", "xhigh", "max"])
def test_validate_reasoning_effort_accepts_kimi_supported_values(effort):
    assert (
        validate_reasoning_effort("bedrock/global.moonshotai.kimi-k3.1", effort)
        == effort
    )
    assert (
        validate_reasoning_effort("projectdavid/kimi-k3.1", ReasoningEffort(effort))
        == effort
    )
    assert (
        validate_reasoning_effort("bedrock/global.moonshotai.kimi-k3", effort) == effort
    )


def test_validate_reasoning_effort_gracefully_rejects_unsupported_models_and_values():
    assert validate_reasoning_effort("bedrock/global.amazon.ergo-1.0", None) is None
    assert validate_reasoning_effort("openai/gpt-4o", None) is None

    with pytest.raises(ValueError, match="does not support configurable"):
        validate_reasoning_effort("bedrock/global.amazon.ergo-1.0", "high")

    with pytest.raises(ValueError, match="does not support configurable"):
        validate_reasoning_effort("openai/gpt-4o", "low")

    with pytest.raises(ValueError, match="Unsupported reasoning_effort 'minimal'"):
        validate_reasoning_effort("bedrock/global.moonshotai.kimi-k3.1", "minimal")


def test_create_assistant_persists_and_validates_reasoning_effort(monkeypatch):
    fake_db = _FakeDB()
    monkeypatch.setattr(assistants_mod, "SessionLocal", lambda: fake_db)
    svc = AssistantService.__new__(AssistantService)

    created = svc.create_assistant(
        AssistantCreate(
            name="Kimi High",
            model="projectdavid/kimi-k3.1",
            reasoning_effort="high",
        ),
        user_id="user_1",
    )
    assert created.reasoning_effort is ReasoningEffort.high
    assert fake_db.added[0].reasoning_effort == "high"

    # Non-reasoning model with None succeeds cleanly
    fake_db_ergo = _FakeDB()
    monkeypatch.setattr(assistants_mod, "SessionLocal", lambda: fake_db_ergo)
    ergo = svc.create_assistant(
        AssistantCreate(name="Ergo Default", model="projectdavid/ergo-1.0"),
        user_id="user_1",
    )
    assert ergo.reasoning_effort is None

    # Non-reasoning model with explicit effort is rejected with 422
    fake_db_bad = _FakeDB()
    monkeypatch.setattr(assistants_mod, "SessionLocal", lambda: fake_db_bad)
    with pytest.raises(HTTPException) as exc:
        svc.create_assistant(
            AssistantCreate(
                name="Ergo Bad",
                model="projectdavid/ergo-1.0",
                reasoning_effort="high",
            ),
            user_id="user_1",
        )
    assert exc.value.status_code == 422
    assert not fake_db_bad.committed


def test_update_assistant_validates_effort_and_model_switch(monkeypatch):
    def _make_asst(model="bedrock/global.moonshotai.kimi-k3.1", effort="high"):
        return SimpleNamespace(
            id="asst_1",
            object="assistant",
            created_at=int(time.time()),
            name="Kimi",
            description="",
            model=model,
            instructions="",
            tool_configs=[],
            tool_resources={},
            meta_data={},
            top_p=1.0,
            temperature=1.0,
            response_format="auto",
            max_tokens=2048,
            reasoning_effort=effort,
            max_turns=1,
            agent_mode=False,
            web_access=False,
            deep_research=False,
            engineer=False,
            decision_telemetry=False,
            owner_id="user_1",
            is_protected=False,
            deleted_at=None,
            vector_stores=[],
            webhook_url=None,
        )

    svc = AssistantService.__new__(AssistantService)

    # Switching Kimi (effort=high) -> Ergo without clearing fails 422
    asst = _make_asst()
    db_conflict = _FakeDB(assistant=asst)
    monkeypatch.setattr(assistants_mod, "SessionLocal", lambda: db_conflict)
    with pytest.raises(HTTPException) as exc:
        svc.update_assistant(
            "asst_1",
            AssistantUpdate(model="projectdavid/ergo-1.0"),
            user_id="user_1",
        )
    assert exc.value.status_code == 422
    assert not db_conflict.committed

    # Switching Kimi (effort=high) -> Ergo while clearing reasoning_effort=None succeeds
    asst_clear = _make_asst()
    db_clear = _FakeDB(assistant=asst_clear)
    monkeypatch.setattr(assistants_mod, "SessionLocal", lambda: db_clear)
    updated = svc.update_assistant(
        "asst_1",
        AssistantUpdate(model="projectdavid/ergo-1.0", reasoning_effort=None),
        user_id="user_1",
    )
    assert updated.reasoning_effort is None
    assert db_clear.committed

    # Unrelated update preserves existing reasoning_effort
    asst_keep = _make_asst(effort="xhigh")
    db_keep = _FakeDB(assistant=asst_keep)
    monkeypatch.setattr(assistants_mod, "SessionLocal", lambda: db_keep)
    kept = svc.update_assistant(
        "asst_1",
        AssistantUpdate(name="Renamed"),
        user_id="user_1",
    )
    assert kept.reasoning_effort is ReasoningEffort.xhigh
    assert asst_keep.reasoning_effort == "xhigh"
    assert db_keep.committed


def test_create_run_inherits_overrides_and_gracefully_clears_on_model_switch(
    monkeypatch,
):
    assistant = SimpleNamespace(
        id="asst_1",
        owner_id="user_1",
        is_protected=False,
        deleted_at=None,
        model="bedrock/global.moonshotai.kimi-k3.1",
        reasoning_effort="high",
        tool_configs=[],
        tool_resources={},
        deep_research=False,
        temperature=1.0,
        top_p=1.0,
        max_turns=1,
        agent_mode=False,
        meta_data={},
    )
    monkeypatch.setattr(runs_mod, "require_mutable_user", lambda db, uid: None)
    svc = RunService()
    monkeypatch.setattr(svc, "_lock_thread_for_run_creation", lambda *a, **k: None)
    monkeypatch.setattr(svc, "_assert_assistant_access", lambda *a, **k: None)

    def _run_create(**overrides):
        base = dict(
            id="run_tmp",
            assistant_id="asst_1",
            thread_id="thread_1",
            created_at=1,
            expires_at=2,
        )
        base.update(overrides)
        return RunCreate(**base)

    # 1. Inherits assistant reasoning_effort when omitted on Run
    db1 = _FakeDB(assistant=assistant)
    monkeypatch.setattr(runs_mod, "SessionLocal", lambda: db1)
    r1 = svc.create_run(_run_create(), user_id="user_1")
    assert r1.reasoning_effort is ReasoningEffort.high
    assert db1.added[0].reasoning_effort == "high"

    # 2. Explicit Run override wins
    db2 = _FakeDB(assistant=assistant)
    monkeypatch.setattr(runs_mod, "SessionLocal", lambda: db2)
    r2 = svc.create_run(_run_create(reasoning_effort="max"), user_id="user_1")
    assert r2.reasoning_effort is ReasoningEffort.max
    assert db2.added[0].reasoning_effort == "max"

    # 3. Overriding Run model to a non-reasoning model clears inherited effort gracefully
    db3 = _FakeDB(assistant=assistant)
    monkeypatch.setattr(runs_mod, "SessionLocal", lambda: db3)
    r3 = svc.create_run(_run_create(model="projectdavid/ergo-1.0"), user_id="user_1")
    assert r3.reasoning_effort is None
    assert db3.added[0].reasoning_effort is None

    # 4. Explicit reasoning_effort on a non-reasoning Run model fails with 422
    db4 = _FakeDB(assistant=assistant)
    monkeypatch.setattr(runs_mod, "SessionLocal", lambda: db4)
    with pytest.raises(HTTPException) as exc:
        svc.create_run(
            _run_create(model="projectdavid/ergo-1.0", reasoning_effort="low"),
            user_id="user_1",
        )
    assert exc.value.status_code == 422
    assert not db4.committed
