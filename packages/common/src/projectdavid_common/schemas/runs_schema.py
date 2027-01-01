"""
schemas/run_schema.py
Keeps client / server / SDK in sync with the new user_id column on runs.
"""

from enum import Enum
from typing import Annotated, Any, Dict, List, Literal, Optional

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from projectdavid_common.schemas.actions_schema import ActionRead
from projectdavid_common.schemas.enums import ReasoningEffort


# --------------------------------------------------------------------------- #
#  Status enum (unchanged)
# --------------------------------------------------------------------------- #
class RunStatus(str, Enum):
    queued = "queued"
    in_progress = "in_progress"
    pending_action = "action_required"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"
    pending = "pending"
    processing = "processing"
    expired = "expired"
    retrying = "retrying"


class TruncationStrategy(str, Enum):
    auto = "auto"
    disabled = "disabled"


# --------------------------------------------------------------------------- #
#  Read-only inference accounting; no billing or estimated/provider mixing.
# --------------------------------------------------------------------------- #
_NonNegative = Annotated[int, Field(ge=0, strict=True)]


class RunTokenCounts(BaseModel):
    """Known token sums only. Null means no observation, not zero tokens."""

    input_tokens: Optional[_NonNegative]
    output_tokens: Optional[_NonNegative]
    total_tokens: Optional[_NonNegative]
    cached_input_tokens: Optional[_NonNegative]
    reasoning_output_tokens: Optional[_NonNegative]
    # Older servers omit this field; absence is unknown, never zero.
    cache_write_input_tokens: Optional[_NonNegative] = None


class RunTokenCoverage(BaseModel):
    """Coverage for one token field relative to all recorded attempts."""

    observed_attempts: _NonNegative
    final_attempts: _NonNegative
    unknown_attempts: _NonNegative


class RunTokenFieldCoverage(BaseModel):
    input_tokens: RunTokenCoverage
    output_tokens: RunTokenCoverage
    total_tokens: RunTokenCoverage
    cached_input_tokens: RunTokenCoverage
    reasoning_output_tokens: RunTokenCoverage
    cache_write_input_tokens: Optional[RunTokenCoverage] = None


class RunUsageMeasurement(RunTokenCounts):
    attempt_count: _NonNegative
    coverage: RunTokenFieldCoverage


class RunUsageBreakdown(RunTokenCounts):
    """Top-level token counts are provider observations, never estimates."""

    attempt_count: _NonNegative
    in_flight_attempts: _NonNegative
    unavailable_attempts: _NonNegative
    provider_reported: RunUsageMeasurement
    estimated: RunUsageMeasurement


class RunUsageSummary(RunUsageBreakdown):
    """Lifetime of this Run plus attempts naming it as their verified root."""

    scope: Literal["run_and_root_descendants"]
    coverage_scope: Literal["recorded_attempts_only"]
    direct: RunUsageBreakdown
    delegated: RunUsageBreakdown


def _read_run_usage(value):
    # Older servers exposed a caller-writable JSON field. Do not promote that
    # unversioned data into the authoritative accounting contract. A payload
    # claiming the new contract must still pass full schema validation.
    if value is None or isinstance(value, RunUsageSummary):
        return value
    if isinstance(value, dict) and ("scope" in value or "coverage_scope" in value):
        return value
    return None


RunUsageRead = Annotated[Optional[RunUsageSummary], BeforeValidator(_read_run_usage)]


# --------------------------------------------------------------------------- #
#  Base-level model returned by most endpoints
# --------------------------------------------------------------------------- #
class Run(BaseModel):
    id: str
    user_id: Optional[str] = Field(
        default=None,
        description="Filled in by the server from the caller’s API-key. "
        "Clients MAY omit or set to None.",
    )

    assistant_id: str
    cancelled_at: Optional[int]
    completed_at: Optional[int]
    # The model turns the Run has taken, over all the calls that continued it. Older servers
    # omit it.
    current_turn: Optional[int] = Field(
        default=None, json_schema_extra={"readOnly": True}
    )
    created_at: int
    expires_at: int
    failed_at: Optional[int]
    incomplete_details: Optional[str]
    instructions: Optional[str] = None
    last_error: Optional[str]
    max_completion_tokens: Optional[int]
    max_prompt_tokens: Optional[int]
    reasoning_effort: Optional[ReasoningEffort] = None
    meta_data: Dict[str, Any]
    model: str
    object: str
    parallel_tool_calls: bool
    required_action: Optional[str]
    response_format: str
    started_at: Optional[int]
    status: RunStatus
    thread_id: str
    tool_choice: str
    tools: List[Dict[str, Any]] = Field(default_factory=list)
    # Accept 'auto' or None on read
    truncation_strategy: Optional[TruncationStrategy] = None
    usage: RunUsageRead = Field(default=None, json_schema_extra={"readOnly": True})
    temperature: float
    top_p: float
    tool_resources: Dict[str, Any]
    model_config = ConfigDict(from_attributes=True)


# --------------------------------------------------------------------------- #
#  Payload used by SDK / tests when creating runs
#  user_id, id and the times are optional - the server sets its own
# --------------------------------------------------------------------------- #
class RunCreate(BaseModel):
    id: Optional[str] = None
    assistant_id: str
    user_id: Optional[str] = Field(
        default=None,
        json_schema_extra={"readOnly": True},
    )
    cancelled_at: Optional[int] = None
    completed_at: Optional[int] = None
    created_at: Optional[int] = None
    expires_at: Optional[int] = None
    failed_at: Optional[int] = None
    incomplete_details: Optional[Dict[str, Any]] = None
    instructions: Optional[str] = None
    last_error: Optional[str] = None
    max_completion_tokens: Optional[int] = 1000
    max_prompt_tokens: Optional[int] = 500
    reasoning_effort: Optional[ReasoningEffort] = None
    meta_data: Dict[str, Any] = Field(default_factory=dict)
    model: Optional[str] = None
    object: str = "run"
    parallel_tool_calls: bool = False
    required_action: Optional[str] = None
    response_format: str = "text"
    started_at: Optional[int] = None
    status: RunStatus = RunStatus.pending
    thread_id: str
    tool_choice: str = "none"
    # Optional so callers can omit and let DB default 'auto' apply
    truncation_strategy: Optional[TruncationStrategy] = None
    usage: Optional[Any] = None
    temperature: float = 0.7
    top_p: float = 0.9
    tool_resources: Optional[Dict[str, Any]] = None
    model_config = ConfigDict(from_attributes=True)


# --------------------------------------------------------------------------- #
#  Rich read model with actions attached
# --------------------------------------------------------------------------- #
class RunReadDetailed(BaseModel):
    id: str
    user_id: str
    assistant_id: str
    cancelled_at: Optional[int] = None
    completed_at: Optional[int] = None
    current_turn: Optional[int] = Field(
        default=None, json_schema_extra={"readOnly": True}
    )
    created_at: int
    expires_at: Optional[int] = None
    failed_at: Optional[int] = None
    incomplete_details: Optional[str] = None
    instructions: Optional[str] = None
    last_error: Optional[str] = None
    max_completion_tokens: Optional[int] = 1000
    max_prompt_tokens: Optional[int] = 500
    reasoning_effort: Optional[ReasoningEffort] = None
    meta_data: Dict[str, Any]
    model: str
    object: str
    parallel_tool_calls: bool
    required_action: Optional[str] = None
    response_format: str
    started_at: Optional[int] = None
    status: RunStatus
    thread_id: str
    tool_choice: Optional[str] = None
    tools: List[Dict[str, Any]] = Field(default_factory=list)
    # Accept 'auto' or None on read
    truncation_strategy: Optional[TruncationStrategy] = None
    usage: RunUsageRead = Field(default=None, json_schema_extra={"readOnly": True})
    temperature: float
    top_p: float
    tool_resources: Dict[str, Any]
    actions: List[ActionRead] = Field(default_factory=list)
    model_config = ConfigDict(from_attributes=True)


# --------------------------------------------------------------------------- #
#  Small helper for the status-only update endpoint
# --------------------------------------------------------------------------- #
class RunStatusUpdate(BaseModel):
    status: RunStatus


# --------------------------------------------------------------------------- #
#  Small helper for the status-only update endpoint
# --------------------------------------------------------------------------- #
class RunListResponse(BaseModel):
    object: Literal["list"] = "list"
    data: List[Run]
    first_id: Optional[str] = None
    last_id: Optional[str] = None
    has_more: bool = False
