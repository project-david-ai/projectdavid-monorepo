# src/projectdavid/entity.py
import logging
import os
from typing import Optional

from dotenv import load_dotenv

from .clients.actions_client import ActionsClient
from .clients.api_key_client import ApiKeysClient
from .clients.assistants_client import AssistantsClient
from .clients.coding_capabilities_client import CodingCapabilitiesClient
from .clients.computer_client import ComputerClient
from .clients.datasets_client import DatasetsClient
from .clients.deployments_client import DeploymentsClient
from .clients.files_client import FileClient
from .clients.git_client import GitClient
from .clients.inference_client import InferenceClient
from .clients.mcp_client import McpClient
from .clients.memories_client import MemoriesClient
from .clients.messages_client import MessagesClient
from .clients.models_client import ModelsClient
from .clients.network_credentials_client import NetworkCredentialsClient
from .clients.provider_keys_client import ProviderKeysClient
from .clients.registry_client import RegistryClient
from .clients.runs import RunsClient
from .clients.scratchpads_client import ScratchpadsClient
from .clients.synchronous_inference_wrapper import SynchronousInferenceStream
from .clients.threads_client import ThreadsClient
from .clients.tools import ToolsClient
from .clients.training_client import TrainingClient
from .clients.usage_client import UsageClient
from .clients.users_client import UsersClient
from .clients.vectors import VectorStoreClient
from .clients.workspaces_client import WorkspacesClient
from .utils.run_monitor import HttpRunMonitor

# Initialize logging utility.
logging_utility = logging.getLogger(__name__)


class MissingAPIKeyError(ValueError):
    """Raised when no API key is provided via arg or ENTITIES_API_KEY env var."""


class Entity:
    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
    ):
        """
        Initialize the main client with configuration.
        Optionally, a configuration object can be injected to decouple from environment variables.
        """

        # -------- 1. Resolve key  -------------------------------------------------
        self.api_key = (
            api_key
            or os.getenv("ENTITIES_API_KEY")  # new variable name
            or os.getenv("API_KEY")  # legacy support, if you like
        )

        if not self.api_key:
            raise MissingAPIKeyError(
                "No API key supplied. Set ENTITIES_API_KEY in your environment "
                "or pass api_key='sk-...' when creating the client."
            )

        self.base_url = base_url or os.getenv(
            "ENTITIES_BASE_URL", "http://localhost:80/"
        )

        logging_utility.info("Entity initialized with base_url: %s", self.base_url)

        # Lazy initialization caches for service instances.
        self._users_client: Optional[UsersClient] = None
        self._assistants_client: Optional[AssistantsClient] = None
        self._thread_service: Optional[ThreadsClient] = None
        self._messages_client: Optional[MessagesClient] = None
        self._mcp_client: Optional[McpClient] = None
        self._provider_keys_client: Optional[ProviderKeysClient] = None

        self._runs_client: Optional[RunsClient] = None
        self._usage_client: Optional[UsageClient] = None
        self._scratchpads_client: Optional[ScratchpadsClient] = None
        self._memories_client: Optional[MemoriesClient] = None
        self._actions_client: Optional[ActionsClient] = None
        self._tools_client: Optional[ToolsClient] = None
        self._computer_client: Optional[ComputerClient] = None

        self._inference_client: Optional[InferenceClient] = None
        self._file_client: Optional[FileClient] = None
        self._vectors_client: Optional[VectorStoreClient] = None
        self._api_key_client: Optional[ApiKeysClient] = None
        self._datasets_client: Optional[DatasetsClient] = None
        self._training_client: Optional[TrainingClient] = None
        self._registry_client: Optional[RegistryClient] = None
        self._models_client: Optional[ModelsClient] = None
        self._deployments_client: Optional[DeploymentsClient] = None
        self._workspaces_client: Optional[WorkspacesClient] = None
        self._git_client: Optional[GitClient] = None
        self._network_credentials_client: Optional[NetworkCredentialsClient] = None
        self._coding_capabilities_client: Optional[CodingCapabilitiesClient] = None

        # Utils
        self._run_monitor: Optional[HttpRunMonitor] = None

    @property
    def users(self) -> UsersClient:
        if self._users_client is None:
            self._users_client = UsersClient(
                base_url=self.base_url, api_key=self.api_key
            )
        return self._users_client

    @property
    def assistants(self) -> AssistantsClient:
        if self._assistants_client is None:
            self._assistants_client = AssistantsClient(
                base_url=self.base_url, api_key=self.api_key
            )
        return self._assistants_client

    @property
    def threads(self) -> ThreadsClient:
        if self._thread_service is None:
            self._thread_service = ThreadsClient(
                base_url=self.base_url, api_key=self.api_key
            )
        return self._thread_service

    @property
    def messages(self) -> MessagesClient:
        if self._messages_client is None:
            self._messages_client = MessagesClient(
                base_url=self.base_url, api_key=self.api_key
            )
        return self._messages_client

    @property
    def mcp(self) -> McpClient:
        if self._mcp_client is None:
            self._mcp_client = McpClient(
                base_url=self.base_url,
                api_key=self.api_key,
            )
        return self._mcp_client

    @property
    def provider_keys(self) -> ProviderKeysClient:
        if self._provider_keys_client is None:
            self._provider_keys_client = ProviderKeysClient(
                base_url=self.base_url,
                api_key=self.api_key,
            )
        return self._provider_keys_client

    def submit_function_call_output(self, thread, assistant_id, tool_id, content):
        """Hand in what your function answered to the call whose Action is ``tool_id``."""
        self.messages.submit_tool_output(
            thread_id=thread,
            assistant_id=assistant_id,
            tool_id=tool_id,
            content=content,
        )

    @property
    def runs(self) -> RunsClient:
        if self._runs_client is None:
            self._runs_client = RunsClient(base_url=self.base_url, api_key=self.api_key)
        return self._runs_client

    @property
    def workspaces(self) -> WorkspacesClient:
        """The coding workspace of a thread (spec 016)."""
        if self._workspaces_client is None:
            self._workspaces_client = WorkspacesClient(
                base_url=self.base_url, api_key=self.api_key
            )
        return self._workspaces_client

    @property
    def git(self) -> GitClient:
        """The owner's linked GitHub account, for git in coding sessions (spec 016)."""
        if self._git_client is None:
            self._git_client = GitClient(base_url=self.base_url, api_key=self.api_key)
        return self._git_client

    @property
    def network_credentials(self) -> NetworkCredentialsClient:
        """The owner's credentials for hosts that coding sessions reach (spec 016)."""
        if self._network_credentials_client is None:
            self._network_credentials_client = NetworkCredentialsClient(
                base_url=self.base_url, api_key=self.api_key
            )
        return self._network_credentials_client

    @property
    def coding_capabilities(self) -> CodingCapabilitiesClient:
        """What the deployment offers the owner of the key for coding sessions (spec 016)."""
        if self._coding_capabilities_client is None:
            self._coding_capabilities_client = CodingCapabilitiesClient(
                base_url=self.base_url, api_key=self.api_key
            )
        return self._coding_capabilities_client

    @property
    def usage(self) -> UsageClient:
        if self._usage_client is None:
            self._usage_client = UsageClient(
                base_url=self.base_url, api_key=self.api_key
            )
        return self._usage_client

    @property
    def memories(self) -> MemoriesClient:
        """What agents have saved about the account's end users (memory across sessions)."""
        if self._memories_client is None:
            self._memories_client = MemoriesClient(
                base_url=self.base_url, api_key=self.api_key
            )
        return self._memories_client

    @property
    def scratchpads(self) -> ScratchpadsClient:
        if self._scratchpads_client is None:
            self._scratchpads_client = ScratchpadsClient(
                base_url=self.base_url,
                api_key=self.api_key,
            )

        return self._scratchpads_client

    @property
    def actions(self) -> ActionsClient:
        if self._actions_client is None:
            self._actions_client = ActionsClient(
                base_url=self.base_url, api_key=self.api_key
            )
        return self._actions_client

    @property
    def tools(self) -> ToolsClient:
        if self._tools_client is None:
            self._tools_client = ToolsClient(
                base_url=self.base_url, api_key=self.api_key
            )
        return self._tools_client

    @property
    def computer(self) -> ComputerClient:
        if self._computer_client is None:
            self._computer_client = ComputerClient(
                base_url=self.base_url, api_key=self.api_key
            )
        return self._computer_client

    @property
    def inference(self) -> InferenceClient:
        if self._inference_client is None:
            self._inference_client = InferenceClient(
                base_url=self.base_url, api_key=self.api_key
            )
        return self._inference_client

    @property
    def synchronous_inference_stream(self) -> SynchronousInferenceStream:
        """
        Provides a fresh synchronous stream wrapper for each request.
        Keep the returned wrapper in a local variable for setup and streaming.
        Automatically binds the Runs, Actions, and Messages clients so that
        StreamEvents (like ToolCallRequestEvent) are executable.
        """
        return SynchronousInferenceStream.for_request(
            inference=self.inference,
            runs_client=self.runs,
            actions_client=self.actions,
            messages_client=self.messages,
            assistants_client=self.assistants,
        )

    @property
    def files(self) -> FileClient:
        if self._file_client is None:
            self._file_client = FileClient(base_url=self.base_url, api_key=self.api_key)
        return self._file_client

    @property
    def vectors(self) -> VectorStoreClient:
        if self._vectors_client is None:
            self._vectors_client = VectorStoreClient(
                base_url=self.base_url,
                api_key=self.api_key,
            )

        return self._vectors_client

    # ----------------------------------
    # Fine tuning
    # ----------------------------------
    @property
    def datasets(self) -> DatasetsClient:
        if self._datasets_client is None:
            self._datasets_client = DatasetsClient(
                base_url=self.base_url,
                api_key=self.api_key,
            )

        return self._datasets_client

    @property
    def training(self) -> TrainingClient:
        if self._training_client is None:
            self._training_client = TrainingClient(
                base_url=self.base_url,
                api_key=self.api_key,
            )

        return self._training_client

    @property
    def registry(self) -> RegistryClient:
        if self._registry_client is None:
            self._registry_client = RegistryClient(
                base_url=self.base_url,
                api_key=self.api_key,
            )
        return self._registry_client

    @property
    def models(self) -> ModelsClient:
        if self._models_client is None:
            self._models_client = ModelsClient(
                base_url=self.base_url,
                api_key=self.api_key,
            )
        return self._models_client

    @property
    def deployments(self) -> DeploymentsClient:
        if self._deployments_client is None:
            self._deployments_client = DeploymentsClient(
                base_url=self.base_url,
                api_key=self.api_key,
            )
        return self._deployments_client

    @property
    def keys(self) -> ApiKeysClient:
        if self._api_key_client is None:
            if not self.base_url:
                raise ValueError("base_url is required to initialise ApiKeysClient")
            if not self.api_key:
                raise ValueError("api_key is required to initialise ApiKeysClient")
            self._api_key_client = ApiKeysClient(
                base_url=self.base_url, api_key=self.api_key
            )
        return self._api_key_client
