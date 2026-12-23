"""Regression tests for white-labelled managed model IDs across customer surfaces."""

from types import SimpleNamespace

import pytest
from projectdavid_orm import InferenceUsageAttempt
from sqlalchemy.engine import create_engine
from sqlalchemy.orm import sessionmaker

from src.api.entities_api.clients.bedrock_models import (
    INTERNAL_TO_PUBLIC_MODELS,
    MODELS,
    PUBLIC_MODEL_IDS,
    PUBLIC_MODELS,
    PUBLIC_TO_INTERNAL_MODELS,
    is_managed_vision_model,
    resolve_managed_model_id,
    to_public_model_id,
    to_public_provider,
)
from src.api.entities_api.services import (
    coding_condensation,
    coding_tool,
    openai_compat_service,
)
from src.api.entities_api.services.assistants_service import AssistantService
from src.api.entities_api.services.inference_usage_query_service import (
    UsageFilters,
    _project_attempt,
    list_usage_attempts,
    summarize_usage,
)
from src.api.entities_api.services.runs_service import RunService


def test_every_public_model_has_unique_canonical_mapping_and_private_has_none():
    assert len(PUBLIC_MODEL_IDS) == len(PUBLIC_MODELS) == 8
    assert len(PUBLIC_TO_INTERNAL_MODELS) == len(INTERNAL_TO_PUBLIC_MODELS) == 8
    for upstream, spec in MODELS.items():
        internal = f"bedrock/{upstream}"
        if spec.public:
            assert spec.public_id is not None
            assert spec.public_id.startswith("projectdavid/")
            assert "bedrock" not in spec.public_id.lower()
            assert resolve_managed_model_id(spec.public_id) == internal
            assert resolve_managed_model_id(internal) == internal
            assert to_public_model_id(internal) == spec.public_id
            assert to_public_model_id(spec.public_id) == spec.public_id
        else:
            assert spec.public_id is None
            assert resolve_managed_model_id(internal) is None
            assert internal not in INTERNAL_TO_PUBLIC_MODELS


@pytest.mark.parametrize(
    "bad_id",
    [
        "",
        "   ",
        "bedrock/us.amazon.ergo-1.0",
        "projectdavid/us.amazon.ergo-1.0",
        "projectdavid/global.amazon.ergo-1.0",
        "PROJECTDAVID/ergo-1.0",
        "BEDROCK/global.amazon.ergo-1.0",
        "projectdavid/Kimi-K3",
        "global.moonshotai.kimi-k3",
        "projectdavid/unknown",
        "together-ai/meta-llama/Llama-3.3-70B-Instruct",
        "vllm/local-model",
    ],
)
def test_unknown_private_and_case_variant_ids_never_resolve(bad_id):
    assert resolve_managed_model_id(bad_id) is None


def test_byok_and_local_models_pass_through_unchanged():
    for model in (
        "together-ai/meta-llama/Llama-3.3-70B-Instruct",
        "hyperbolic/deepseek-ai/DeepSeek-V3",
        "deepseek-ai/deepseek-flash",
        "vllm/org/open-model",
        "ollama/llama3",
    ):
        assert to_public_model_id(model) == model
    assert to_public_provider("bedrock") == "projectdavid"
    assert to_public_provider("together-ai") == "together-ai"


def test_vision_and_coding_helpers_accept_public_and_internal_ids():
    assert is_managed_vision_model("projectdavid/kimi-k3") is True
    assert is_managed_vision_model("bedrock/global.moonshotai.kimi-k3") is True
    assert is_managed_vision_model("projectdavid/qwen3-vl-235b-a22b") is True
    assert is_managed_vision_model("projectdavid/ergo-1.0") is False
    assert is_managed_vision_model("together-ai/vision") is False

    assert coding_condensation.context_window(
        "projectdavid/qwen3-coder-next"
    ) == coding_condensation.context_window("bedrock/qwen.qwen3-coder-next")
    assert coding_tool.completion_cap(
        "projectdavid/qwen3-coder-next"
    ) == coding_tool.completion_cap("bedrock/qwen.qwen3-coder-next")


def test_run_read_model_canonicalizes_historical_managed_id_without_mutation():
    run_obj = SimpleNamespace(
        id="run_1",
        user_id="usr_1",
        assistant_id="asst_1",
        cancelled_at=None,
        completed_at=100,
        created_at=90,
        expires_at=200,
        failed_at=None,
        incomplete_details=None,
        instructions="hi",
        last_error=None,
        max_completion_tokens=100,
        max_prompt_tokens=100,
        meta_data={},
        model="bedrock/global.moonshotai.kimi-k3",
        object="thread.run",
        parallel_tool_calls=True,
        required_action=None,
        response_format="text",
        started_at=95,
        status="completed",
        thread_id="thr_1",
        tool_choice="none",
        tools=[],
        truncation_strategy="auto",
        temperature=0.7,
        top_p=0.9,
        tool_resources={},
    )
    read_model = RunService()._to_read_model(run_obj)
    assert read_model.model == "projectdavid/kimi-k3"
    assert (
        RunService()._to_read_model(run_obj, public=False).model
        == "bedrock/global.moonshotai.kimi-k3"
    )
    assert run_obj.model == "bedrock/global.moonshotai.kimi-k3"

    run_obj.model = "together-ai/meta-llama/Llama-3.3-70B-Instruct"
    assert (
        RunService()._to_read_model(run_obj).model
        == "together-ai/meta-llama/Llama-3.3-70B-Instruct"
    )


def test_assistant_read_model_canonicalizes_historical_managed_id():
    db_asst = SimpleNamespace(
        id="asst_1",
        object="assistant",
        created_at=100,
        name="Test",
        description=None,
        model="bedrock/global.moonshotai.kimi-k3.1",
        instructions="help",
        tool_resources=None,
        meta_data=None,
        top_p=1.0,
        temperature=1.0,
        response_format="auto",
        max_tokens=None,
        max_turns=1,
        agent_mode=False,
        web_access=False,
        deep_research=False,
        engineer=False,
        decision_telemetry=False,
        owner_id="usr_1",
        is_protected=False,
        tool_configs=[],
    )
    svc = AssistantService.__new__(AssistantService)
    read_model = svc.map_to_read_model(db_asst)
    assert read_model.model == "projectdavid/kimi-k3.1"
    assert (
        svc.map_to_read_model(db_asst, public=False).model
        == "bedrock/global.moonshotai.kimi-k3.1"
    )


def test_openai_catalogue_exposes_only_canonical_ids_and_resolves_legacy_aliases(
    monkeypatch,
):
    monkeypatch.setenv("BEDROCK_ENABLED", "true")
    monkeypatch.setenv("MANAGED_BILLING_TRANSPORT_ENABLED", "true")
    monkeypatch.setenv("MANAGED_BILLING_ROUTING_ENABLED", "true")
    monkeypatch.setenv("OPENAI_COMPAT_SOURCES", "managed")
    entries = openai_compat_service._managed_entries("usr_1")
    ids = {entry.id for entry in entries}
    assert ids == set(PUBLIC_MODEL_IDS)
    assert not any("bedrock" in entry_id for entry_id in ids)

    entry_from_public = openai_compat_service.find_model(
        None, "usr_1", "projectdavid/qwen3-coder-next"
    )
    entry_from_legacy = openai_compat_service.find_model(
        None, "usr_1", "bedrock/qwen.qwen3-coder-next"
    )
    assert entry_from_public.id == "projectdavid/qwen3-coder-next"
    assert entry_from_legacy.id == "projectdavid/qwen3-coder-next"
    assert entry_from_legacy.internal_id == "bedrock/qwen.qwen3-coder-next"

    for hidden in ("bedrock/us.amazon.ergo-1.0", "projectdavid/us.amazon.ergo-1.0"):
        with pytest.raises(openai_compat_service.CompatError) as exc:
            openai_compat_service.find_model(None, "usr_1", hidden)
        assert exc.value.status == 404


def test_usage_projection_hides_bedrock_and_upstream_model_and_merges_groups():
    projected_managed = _project_attempt(
        {
            "attempt_id": "att_1",
            "provider": "bedrock",
            "requested_model": "bedrock/global.moonshotai.kimi-k3",
            "upstream_model": "global.moonshotai.kimi-k3",
            "conflicting_response_ids": False,
        }
    )
    assert projected_managed["provider"] == "projectdavid"
    assert projected_managed["requested_model"] == "projectdavid/kimi-k3"
    assert projected_managed["upstream_model"] is None

    projected_byok = _project_attempt(
        {
            "attempt_id": "att_2",
            "provider": "together-ai",
            "requested_model": "together-ai/model",
            "upstream_model": "model",
            "conflicting_response_ids": False,
        }
    )
    assert projected_byok["provider"] == "together-ai"
    assert projected_byok["requested_model"] == "together-ai/model"
    assert projected_byok["upstream_model"] == "model"

    engine = create_engine("sqlite:///:memory:")
    InferenceUsageAttempt.__table__.create(engine)
    Session = sessionmaker(bind=engine)
    with Session() as db:
        db.add_all(
            [
                InferenceUsageAttempt(
                    attempt_id="a1",
                    owner_user_id="usr_1",
                    provider="bedrock",
                    requested_model="bedrock/global.moonshotai.kimi-k3",
                    upstream_model="global.moonshotai.kimi-k3",
                    logical_request_id="req_1",
                    created_at_us=100,
                    started_at_us=100,
                    finished_at_us=110,
                    transport_status="completed",
                    authority="provider_reported",
                    usage_is_final=True,
                    input_tokens=10,
                    output_tokens=5,
                    total_tokens=15,
                    invalid_usage_frames=0,
                    conflicting_response_ids=False,
                ),
                InferenceUsageAttempt(
                    attempt_id="a2",
                    owner_user_id="usr_1",
                    provider="together-ai",
                    requested_model="together-ai/m",
                    upstream_model="m",
                    logical_request_id="req_2",
                    created_at_us=200,
                    started_at_us=200,
                    finished_at_us=210,
                    transport_status="completed",
                    authority="provider_reported",
                    usage_is_final=True,
                    input_tokens=20,
                    output_tokens=10,
                    total_tokens=30,
                    invalid_usage_frames=0,
                    conflicting_response_ids=False,
                ),
            ]
        )
        db.commit()

        by_provider = summarize_usage(db, owner_user_id="usr_1", group_by="provider")
        assert [g["key"] for g in by_provider["groups"]] == [
            "projectdavid",
            "together-ai",
        ]

        by_model = summarize_usage(db, owner_user_id="usr_1", group_by="model")
        assert [g["key"] for g in by_model["groups"]] == [
            "projectdavid/kimi-k3",
            "together-ai/m",
        ]

        filtered = list_usage_attempts(
            db,
            owner_user_id="usr_1",
            filters=UsageFilters(provider="projectdavid", model="projectdavid/kimi-k3"),
        )
        assert len(filtered["data"]) == 1
        assert filtered["data"][0]["provider"] == "projectdavid"
        assert filtered["data"][0]["requested_model"] == "projectdavid/kimi-k3"
        assert filtered["data"][0]["upstream_model"] is None
