# projectdavid/__init__.py
from projectdavid._version import MIN_COMPATIBLE_API_VERSION, SDK_VERSION

from .entity import Entity

# Expose events so users can import them cleanly
from .events import (
    CodeExecutionGeneratedFileEvent,
    CodeExecutionOutputEvent,
    CodingApprovalEvent,
    CodingCallEvent,
    CodingEditEvent,
    CodingOutputEvent,
    CodingResultEvent,
    CodingSteeringEvent,
    CodingStreamEvent,
    ComputerExecutionOutputEvent,
    ContentEvent,
    DecisionEvent,
    FileSearchStatusEvent,
    HotCodeEvent,
    PlanEvent,
    ReasoningEvent,
    StreamEvent,
    ToolCallRequestEvent,
    WebImageResult,
    WebMediaEvent,
    WebMediaResult,
    WebStatusEvent,
    WebVideoResult,
)

__all__ = [
    "Entity",
    "SDK_VERSION",
    "MIN_COMPATIBLE_API_VERSION",
    "StreamEvent",
    "ContentEvent",
    "ReasoningEvent",
    "HotCodeEvent",
    "CodeExecutionOutputEvent",
    "CodeExecutionGeneratedFileEvent",
    "ComputerExecutionOutputEvent",
    "CodingCallEvent",
    "CodingOutputEvent",
    "CodingEditEvent",
    "CodingResultEvent",
    "CodingApprovalEvent",
    "CodingSteeringEvent",
    "CodingStreamEvent",
    "DecisionEvent",
    "ToolCallRequestEvent",
    "WebStatusEvent",
    "FileSearchStatusEvent",
    "WebMediaEvent",
    "WebMediaResult",
    "WebImageResult",
    "WebVideoResult",
]
