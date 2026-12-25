import pytest
from pydantic import ValidationError

from projectdavid_common.schemas.assistants_schema import (
    AssistantCreate,
    AssistantRead,
    AssistantUpdate,
)
from projectdavid_common.schemas.enums import ReasoningEffort
from projectdavid_common.schemas.runs_schema import Run, RunCreate, RunReadDetailed
from projectdavid_common.schemas.stream_schema import StreamRequest
from projectdavid_common.validation import ValidationInterface


def test_reasoning_effort_enum_and_export():
    assert ValidationInterface.ReasoningEffort is ReasoningEffort
    assert [e.value for e in ReasoningEffort] == [
        "none",
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
    ]


@pytest.mark.parametrize("effort", ["none", "low", "medium", "high", "xhigh", "max"])
def test_assistant_schemas_accept_valid_reasoning_effort(effort):
    created = AssistantCreate(
        name="Test",
        model="projectdavid/kimi-k3.1",
        reasoning_effort=effort,
    )
    assert created.reasoning_effort is ReasoningEffort(effort)

    updated = AssistantUpdate(reasoning_effort=effort)
    assert updated.reasoning_effort is ReasoningEffort(effort)

    read = AssistantRead(
        id="asst_1",
        object="assistant",
        created_at=1,
        name="Test",
        model="projectdavid/kimi-k3.1",
        top_p=1.0,
        temperature=1.0,
        response_format="auto",
        max_turns=1,
        agent_mode=False,
        web_access=False,
        deep_research=False,
        engineer=False,
        decision_telemetry=False,
        reasoning_effort=effort,
    )
    assert read.reasoning_effort is ReasoningEffort(effort)


def test_assistant_schemas_default_to_none_and_reject_invalid():
    assert AssistantCreate(name="T", model="m").reasoning_effort is None
    assert AssistantUpdate().reasoning_effort is None
    with pytest.raises(ValidationError):
        AssistantCreate(name="T", model="m", reasoning_effort="minimal")
    with pytest.raises(ValidationError):
        AssistantUpdate(reasoning_effort="ultra")


def test_run_and_stream_schemas_default_to_none_and_validate():
    rc = RunCreate(
        id="run_1",
        assistant_id="asst_1",
        thread_id="thread_1",
        created_at=1,
        expires_at=2,
    )
    assert rc.reasoning_effort is None
    assert (
        RunCreate(
            id="run_1",
            assistant_id="asst_1",
            thread_id="thread_1",
            created_at=1,
            expires_at=2,
            reasoning_effort="max",
        ).reasoning_effort
        is ReasoningEffort.max
    )
    with pytest.raises(ValidationError):
        RunCreate(
            id="run_1",
            assistant_id="asst_1",
            thread_id="thread_1",
            created_at=1,
            expires_at=2,
            reasoning_effort="minimal",
        )

    base_run = dict(
        id="run_1",
        assistant_id="asst_1",
        cancelled_at=None,
        completed_at=None,
        created_at=1,
        expires_at=2,
        failed_at=None,
        incomplete_details=None,
        last_error=None,
        max_completion_tokens=None,
        max_prompt_tokens=None,
        meta_data={},
        model="projectdavid/kimi-k3.1",
        object="run",
        parallel_tool_calls=False,
        required_action=None,
        response_format="text",
        started_at=None,
        status="pending",
        thread_id="thread_1",
        tool_choice="none",
        temperature=0.7,
        top_p=0.9,
        tool_resources={},
    )
    assert Run(**base_run).reasoning_effort is None
    assert (
        Run(**base_run, reasoning_effort="xhigh").reasoning_effort
        is ReasoningEffort.xhigh
    )
    assert RunReadDetailed(**{**base_run, "user_id": "u_1"}).reasoning_effort is None
    assert (
        RunReadDetailed(
            **{**base_run, "user_id": "u_1"}, reasoning_effort="high"
        ).reasoning_effort
        is ReasoningEffort.high
    )

    sr = StreamRequest(
        model="projectdavid/kimi-k3.1",
        thread_id="thread_1",
        message_id="msg_1",
        run_id="run_1",
        assistant_id="asst_1",
    )
    assert sr.reasoning_effort is None
    assert (
        StreamRequest(
            model="projectdavid/kimi-k3.1",
            thread_id="thread_1",
            message_id="msg_1",
            run_id="run_1",
            assistant_id="asst_1",
            reasoning_effort="none",
        ).reasoning_effort
        is ReasoningEffort.none
    )
    with pytest.raises(ValidationError):
        StreamRequest(
            model="projectdavid/kimi-k3.1",
            thread_id="thread_1",
            message_id="msg_1",
            run_id="run_1",
            assistant_id="asst_1",
            reasoning_effort="minimal",
        )
