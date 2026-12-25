from projectdavid_common.schemas.actions_schema import (
    ActionBase,
    ActionCreate,
    ActionList,
    ActionRead,
    ActionStatus,
    ActionUpdate,
)
from projectdavid_common.schemas.api_key_schemas import (
    ApiKeyCreateRequest,
    ApiKeyCreateResponse,
    ApiKeyDetails,
    ApiKeyListResponse,
)
from projectdavid_common.schemas.assistants_schema import (
    AssistantCreate,
    AssistantRead,
    AssistantUpdate,
    PlaygroundBootstrapRequest,
)
from projectdavid_common.schemas.deployment_schemas import (
    ActivateBaseModelRequest,
    ActivateFineTunedModelRequest,
    DeactivateAllResponse,
    DeploymentActivationResponse,
    DeploymentDeactivationResponse,
    DeploymentListResponse,
    DeploymentRecord,
)
from projectdavid_common.schemas.enums import ProviderEnum, ReasoningEffort, StatusEnum
from projectdavid_common.schemas.execution_ledger_schema import (
    DelegationPage,
    DelegationRead,
    ExecutionActorRead,
    ExecutionEpochRead,
    ExecutionEventPage,
    ExecutionEventRead,
    ExecutionPage,
)
from projectdavid_common.schemas.files_schema import (
    FileDeleteResponse,
    FileResponse,
    FileUploadRequest,
)
from projectdavid_common.schemas.inference_schema import ProcessOutput
from projectdavid_common.schemas.mcp_schemas import (
    AssistantMcpToolRead,
    AssistantMcpToolsAttach,
    AssistantMcpToolsDetach,
    McpDiscoveredToolRead,
    McpServerRegistrationCreate,
    McpServerRegistrationRead,
    McpServerRegistrationUpdate,
    McpToolDiscoveryPageRead,
)
from projectdavid_common.schemas.messages_schema import (
    MessageCreate,
    MessageDeleted,
    MessageRead,
    MessageRole,
    MessagesList,
    MessageUpdate,
    ToolMessageCreate,
)
from projectdavid_common.schemas.provider_keys_schemas import (
    ProviderKeyCreate,
    ProviderKeyRead,
    ProviderKeyUpdate,
)
from projectdavid_common.schemas.registry_schemas import (
    BaseModelDeleted,
    BaseModelList,
    BaseModelRead,
    BaseModelRegisterRequest,
    DeactivateModelResponse,
    DeployBaseModelResponse,
)
from projectdavid_common.schemas.runs_schema import (
    Run,
    RunCreate,
    RunListResponse,
    RunReadDetailed,
    RunStatus,
    RunStatusUpdate,
    RunUsageSummary,
    TruncationStrategy,
)
from projectdavid_common.schemas.scratchpads_schema import (
    ScratchpadContentRead,
    ScratchpadContentUpdate,
    ScratchpadCreate,
    ScratchpadDeleted,
    ScratchpadEntryCreate,
    ScratchpadEntryList,
    ScratchpadEntryRead,
    ScratchpadList,
    ScratchpadRead,
    ScratchpadStateCleared,
    ScratchpadUpdate,
)
from projectdavid_common.schemas.stream_schema import StreamRequest
from projectdavid_common.schemas.threads_schema import (
    ThreadCreate,
    ThreadDeleted,
    ThreadIds,
    ThreadParticipant,
    ThreadRead,
    ThreadReadDetailed,
    ThreadUpdate,
)
from projectdavid_common.schemas.training_schema import (
    ActivateModelResponse,
    DatasetCreate,
    DatasetDeleted,
    DatasetFormat,
    DatasetList,
    DatasetRead,
    FineTunedModelCreate,
    FineTunedModelDeleted,
    FineTunedModelList,
    FineTunedModelRead,
    HubPushPayload,
    TrainingConfig,
    TrainingJobCancelResponse,
    TrainingJobCreate,
    TrainingJobList,
    TrainingJobRead,
    TrainingQueueItem,
    TrainingQueueList,
)
from projectdavid_common.schemas.users_schema import (
    UserBase,
    UserCreate,
    UserDeleteResponse,
    UserRead,
    UserUpdate,
)
from projectdavid_common.schemas.vector_search_envelope import (
    AssistantMessage,
    FileCitation,
    FileSearchCall,
    FileSearchEnvelope,
    OutputText,
)
from projectdavid_common.schemas.vectors_schema import (
    EnhancedVectorSearchResult,
    SearchExplanation,
    VectorStoreAddRequest,
    VectorStoreCreate,
    VectorStoreCreateWithSharedId,
    VectorStoreFileCreate,
    VectorStoreFileList,
    VectorStoreFileRead,
    VectorStoreFileUpdate,
    VectorStoreFileUpdateStatus,
    VectorStoreLinkAssistant,
    VectorStoreList,
    VectorStoreRead,
    VectorStoreSearchResult,
    VectorStoreUnlinkAssistant,
    VectorStoreUpdate,
)


class ValidationInterface:
    """
    Exposes Pydantic validation classes, retaining their original naming.

    This interface allows consumers to access the various schemas like:
        - ValidationInterface.FileUploadRequest
        - ValidationInterface.ActionCreate
        - ValidationInterface.ExecutionPage
        - etc.
    """

    # Actions schemas
    ActionBase = ActionBase
    ActionStatus = ActionStatus
    ActionCreate = ActionCreate
    ActionRead = ActionRead
    ActionList = ActionList
    ActionUpdate = ActionUpdate

    # Assistants schemas
    AssistantCreate = AssistantCreate
    AssistantRead = AssistantRead
    AssistantUpdate = AssistantUpdate
    VectorStoreRead = VectorStoreRead
    PlaygroundBootstrapRequest = PlaygroundBootstrapRequest

    # Enum schemas
    ProviderEnum = ProviderEnum
    ReasoningEffort = ReasoningEffort
    StatusEnum = StatusEnum

    # Files schemas
    FileUploadRequest = FileUploadRequest
    FileResponse = FileResponse
    FileDeleteResponse = FileDeleteResponse

    # Inference schemas
    ProcessOutput = ProcessOutput

    # MCP schemas
    McpDiscoveredToolRead = McpDiscoveredToolRead
    McpToolDiscoveryPageRead = McpToolDiscoveryPageRead
    McpServerRegistrationCreate = McpServerRegistrationCreate
    McpServerRegistrationRead = McpServerRegistrationRead
    McpServerRegistrationUpdate = McpServerRegistrationUpdate
    AssistantMcpToolsAttach = AssistantMcpToolsAttach
    AssistantMcpToolsDetach = AssistantMcpToolsDetach
    AssistantMcpToolRead = AssistantMcpToolRead

    # Provider key schemas
    ProviderKeyCreate = ProviderKeyCreate
    ProviderKeyRead = ProviderKeyRead
    ProviderKeyUpdate = ProviderKeyUpdate

    # Messages schemas
    MessageRole = MessageRole
    MessageCreate = MessageCreate
    MessageRead = MessageRead
    MessageUpdate = MessageUpdate
    ToolMessageCreate = ToolMessageCreate
    MessagesList = MessagesList
    MessageDeleted = MessageDeleted

    # Runs schemas
    Run = Run
    RunCreate = RunCreate
    RunReadDetailed = RunReadDetailed
    RunStatus = RunStatus
    TruncationStrategy = TruncationStrategy
    RunStatusUpdate = RunStatusUpdate
    RunListResponse = RunListResponse
    RunUsageSummary = RunUsageSummary

    # Execution ledger schemas
    ExecutionActorRead = ExecutionActorRead
    ExecutionEpochRead = ExecutionEpochRead
    ExecutionPage = ExecutionPage
    DelegationRead = DelegationRead
    DelegationPage = DelegationPage
    ExecutionEventRead = ExecutionEventRead
    ExecutionEventPage = ExecutionEventPage

    # Scratchpad schemas
    ScratchpadCreate = ScratchpadCreate
    ScratchpadRead = ScratchpadRead
    ScratchpadUpdate = ScratchpadUpdate
    ScratchpadList = ScratchpadList
    ScratchpadDeleted = ScratchpadDeleted
    ScratchpadContentUpdate = ScratchpadContentUpdate
    ScratchpadContentRead = ScratchpadContentRead
    ScratchpadEntryCreate = ScratchpadEntryCreate
    ScratchpadEntryRead = ScratchpadEntryRead
    ScratchpadEntryList = ScratchpadEntryList
    ScratchpadStateCleared = ScratchpadStateCleared

    # Threads schemas
    ThreadCreate = ThreadCreate
    ThreadRead = ThreadRead
    ThreadUpdate = ThreadUpdate
    ThreadParticipant = ThreadParticipant
    ThreadReadDetailed = ThreadReadDetailed
    ThreadIds = ThreadIds
    ThreadDeleted = ThreadDeleted

    # Tools schemas

    # Users schemas
    UserBase = UserBase
    UserCreate = UserCreate
    UserRead = UserRead
    UserUpdate = UserUpdate
    UserDeleteResponse = UserDeleteResponse

    # Vector Store schemas

    # Core Vector Store CRUD
    VectorStoreCreate = VectorStoreCreate
    VectorStoreCreateWithSharedId = VectorStoreCreateWithSharedId
    VectorStoreRead = VectorStoreRead
    VectorStoreUpdate = VectorStoreUpdate
    VectorStoreList = VectorStoreList

    # File-level operations
    VectorStoreFileCreate = VectorStoreFileCreate
    VectorStoreFileRead = VectorStoreFileRead
    VectorStoreFileUpdate = VectorStoreFileUpdate
    VectorStoreFileUpdateStatus = VectorStoreFileUpdateStatus
    VectorStoreFileList = VectorStoreFileList

    # Search & Results
    VectorStoreSearchResult = VectorStoreSearchResult
    EnhancedVectorSearchResult = EnhancedVectorSearchResult
    SearchExplanation = SearchExplanation

    # Assistant linking
    VectorStoreLinkAssistant = VectorStoreLinkAssistant
    VectorStoreUnlinkAssistant = VectorStoreUnlinkAssistant

    # Optional: Request wrapper
    VectorStoreAddRequest = VectorStoreAddRequest

    # Key
    ApiKeyCreateRequest = ApiKeyCreateRequest
    ApiKeyCreateResponse = ApiKeyCreateResponse
    ApiKeyDetails = ApiKeyDetails
    ApiKeyListResponse = ApiKeyListResponse

    # Stream
    StreamRequest = StreamRequest

    # Vector Search
    FileCitation = FileCitation
    OutputText = OutputText
    AssistantMessage = AssistantMessage
    FileSearchCall = FileSearchCall
    FileSearchEnvelope = FileSearchEnvelope

    # Training schemas
    DatasetFormat = DatasetFormat
    DatasetCreate = DatasetCreate
    DatasetRead = DatasetRead
    DatasetList = DatasetList
    DatasetDeleted = DatasetDeleted
    TrainingJobCreate = TrainingJobCreate
    TrainingJobRead = TrainingJobRead
    TrainingJobList = TrainingJobList
    FineTunedModelCreate = FineTunedModelCreate
    FineTunedModelRead = FineTunedModelRead
    FineTunedModelList = FineTunedModelList
    FineTunedModelDeleted = FineTunedModelDeleted
    HubPushPayload = HubPushPayload
    ActivateModelResponse = ActivateModelResponse
    TrainingQueueList = TrainingQueueList
    TrainingQueueItem = TrainingQueueItem
    TrainingConfig = TrainingConfig
    TrainingJobCancelResponse = TrainingJobCancelResponse

    # Model Registry
    BaseModelRegisterRequest = BaseModelRegisterRequest
    BaseModelRead = BaseModelRead
    BaseModelList = BaseModelList
    BaseModelDeleted = BaseModelDeleted
    DeactivateModelResponse = DeactivateModelResponse
    DeployBaseModelResponse = DeployBaseModelResponse

    # Deployment Lifecycle
    ActivateBaseModelRequest = ActivateBaseModelRequest
    ActivateFineTunedModelRequest = ActivateFineTunedModelRequest
    DeploymentActivationResponse = DeploymentActivationResponse
    DeploymentDeactivationResponse = DeploymentDeactivationResponse
    DeactivateAllResponse = DeactivateAllResponse
    DeploymentRecord = DeploymentRecord
    DeploymentListResponse = DeploymentListResponse
