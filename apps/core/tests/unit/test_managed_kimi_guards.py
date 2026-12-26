"""Managed Kimi generation limits at the research actor boundary."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from projectdavid_common import ValidationInterface

from src.api.entities_api.clients.bedrock_models import MODELS
from src.api.entities_api.orchestration.workers.bedrock.bedrock_kimi import (
    BedrockKimiWorker,
)
from src.api.entities_api.utilities.assistant_manager import (
    RESEARCH_MAX_TOKENS,
    AssistantManager,
)

MODEL = "global.moonshotai.kimi-k3.1"
CAP = MODELS[MODEL].completion_cap


def options(role, limit):
    worker = SimpleNamespace(_research_output_role=role)
    return BedrockKimiWorker._managed_request_options(worker, MODEL, limit)


@pytest.mark.parametrize("role", ["supervisor", "worker"])
def test_research_actor_default_fits_managed_reservation(role):
    manager = AssistantManager()
    create = AsyncMock()
    manager._native_exec_svc = SimpleNamespace(create_assistant=create)
    factory = (
        manager.create_ephemeral_research_supervisor
        if role == "supervisor"
        else manager.create_ephemeral_worker_assistant
    )
    asyncio.run(factory(user_id="owner"))
    fields = dict(create.await_args.kwargs)
    assert fields.pop("user_id") == "owner"
    actor = ValidationInterface().AssistantCreate(model="gpt-oss-120b", **fields)
    assert actor.max_tokens == RESEARCH_MAX_TOKENS > CAP
    assert options(role, actor.max_tokens) == {
        "max_completion_tokens": CAP,
        "reasoning_effort": "low",
        "prompt_cache_options": {"mode": "explicit", "ttl": "30m"},
    }
    assert options(role, CAP - 1)["max_completion_tokens"] == CAP - 1


@pytest.mark.parametrize(
    "role,limit",
    [
        (None, RESEARCH_MAX_TOKENS),
        ("supervisor", CAP + 1),
        ("worker", float(RESEARCH_MAX_TOKENS)),
        ("worker", True),
        ("worker", 0),
    ],
)
def test_other_invalid_limits_remain_rejected(role, limit):
    with pytest.raises(ValueError, match="Invalid Kimi completion token limit"):
        options(role, limit)
