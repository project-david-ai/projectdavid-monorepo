# src/projectdavid_common/schemas/enums.py
from enum import Enum


class ProviderEnum(str, Enum):
    openai = "openai"
    deepseek = "deepseek"
    hyperbolic = "Hyperbolic"
    togetherai = "togetherai"
    local = "local"


class ReasoningEffort(str, Enum):
    """Canonical reasoning effort levels accepted across model contracts.

    Individual models declare which subset they support; unsupported values
    for a target model must be rejected server-side rather than ignored.
    """

    none = "none"
    low = "low"
    medium = "medium"
    high = "high"
    xhigh = "xhigh"
    max = "max"


class StatusEnum(str, Enum):
    deleted = "deleted"
    active = "active"
    queued = "queued"
    in_progress = "in_progress"
    pending_action = "action_required"
    completed = "completed"
    failed = "failed"
    cancelling = "cancelling"
    cancelled = "cancelled"
    pending = "pending"
    processing = "processing"
    expired = "expired"
    retrying = "retrying"
    offline = "offline"


PLATFORM_TOOLS = [
    "code_interpreter",
    "web_search",
    "vector_store_search",
    "computer",
    "file_search",
]
