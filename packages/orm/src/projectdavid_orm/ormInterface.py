# src/projectdavid_orm/ormInterface.py
from projectdavid_orm.projectdavid_orm.models import (
    AccountErasure,
    Action,
    ApiKey,
    Assistant,
    AssistantMcpTool,
    AuditLog,
    Base,
    BaseModel,
    ComputeNode,
    Credential,
    Dataset,
    File,
    FileStorage,
    FineTunedModel,
    GeneratedArtifact,
    GPUAllocation,
    InferenceDeployment,
    InferenceUsageAttempt,
    McpServerRegistration,
    Message,
    Run,
    Sandbox,
    Scratchpad,
    StatusEnum,
    Thread,
    TrainingJob,
    User,
    VectorStore,
    VectorStoreFile,
    thread_participants,
    user_assistants,
)

# Every model can be imported from here, also those that OrmInterface does not name.
__all__ = [
    "AccountErasure",
    "Action",
    "ApiKey",
    "Assistant",
    "AssistantMcpTool",
    "AuditLog",
    "Base",
    "BaseModel",
    "ComputeNode",
    "Credential",
    "Dataset",
    "File",
    "FileStorage",
    "FineTunedModel",
    "GPUAllocation",
    "GeneratedArtifact",
    "InferenceDeployment",
    "InferenceUsageAttempt",
    "McpServerRegistration",
    "Message",
    "OrmInterface",
    "Run",
    "Sandbox",
    "Scratchpad",
    "StatusEnum",
    "Thread",
    "TrainingJob",
    "User",
    "VectorStore",
    "VectorStoreFile",
    "thread_participants",
    "user_assistants",
]


class OrmInterface:
    """
    Exposes Pydantic validation classes, retaining their original naming.

    This interface allows consumers to access the various schemas like:
        - ValidationInterface.FileUploadRequest
        - ValidationInterface.ActionCreate
        - etc.
    """

    # Api Key model
    ApiKey = ApiKey
    # User model
    User = User
    # GDPR Audit log
    AuditLog = AuditLog
    # Thread model
    Thread = Thread
    # Message model
    Message = Message
    # Run model
    Run = Run
    # Inference consumption ledger
    InferenceUsageAttempt = InferenceUsageAttempt
    # Assistant model
    Assistant = Assistant
    # Action model
    Action = Action
    # Sandbox model
    Sandbox = Sandbox
    # Scratchpad model
    Scratchpad = Scratchpad
    # File model
    File = File
    # Generated artifact association
    GeneratedArtifact = GeneratedArtifact
    # FileStorage model
    FileStorage = FileStorage
    # VectorStore model
    VectorStore = VectorStore
    # VectorStoreFile model
    VectorStoreFile = VectorStoreFile
