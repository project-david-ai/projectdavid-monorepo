"""Shared read-only contract for tenant-owned inference usage."""

from typing import Annotated, List, Literal, Optional, Union

from pydantic import BaseModel, Field, StrictBool, StrictStr

from projectdavid_common.schemas.runs_schema import RunTokenCounts, RunUsageBreakdown

UsageGroupBy = Literal["provider", "model", "assistant", "thread", "day"]
_NonNegative = Annotated[int, Field(ge=0, strict=True)]


class UsageGroup(RunUsageBreakdown):
    """Null means unattributed; day keys are UTC midnight Unix microseconds."""

    key: Optional[Union[StrictStr, _NonNegative]]


class UsageSummary(RunUsageBreakdown):
    scope: Literal["tenant"]
    coverage_scope: Literal["recorded_attempts_only"]
    group_by: Optional[UsageGroupBy]
    groups: List[UsageGroup]


class UsageAttempt(RunTokenCounts):
    """Explicit attempt projection; never includes credentials or prompt text."""

    # Older servers omit this field; absence is unknown, never zero.
    cache_write_input_tokens: Optional[_NonNegative] = None
    attempt_id: str
    provider: str
    requested_model: str
    upstream_model: Optional[str]
    provider_key_id: Optional[str]
    logical_request_id: Optional[str]
    run_id: Optional[str]
    root_run_id: Optional[str]
    thread_id: Optional[str]
    requested_assistant_id: Optional[str]
    effective_assistant_id: Optional[str]
    execution_epoch_id: Optional[str]
    execution_actor_id: Optional[str]
    created_at_us: _NonNegative
    started_at_us: Optional[_NonNegative]
    finished_at_us: Optional[_NonNegative]
    transport_status: Literal[
        "pending",
        "streaming",
        "completed",
        "failed",
        "incomplete",
        "cancelled",
        "closed",
    ]
    authority: Literal["provider_reported", "estimated", "unavailable"]
    usage_is_final: Optional[StrictBool]
    estimator: Optional[str]
    invalid_usage_frames: _NonNegative
    conflicting_response_ids: StrictBool


class UsageAttemptPage(BaseModel):
    object: Literal["list"]
    data: List[UsageAttempt]
    has_more: StrictBool
    next_cursor: Optional[str]
