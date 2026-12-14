from src.api.entities_api.clients.bedrock_runtime_config import BedrockRuntimeConfig
from src.api.entities_api.clients.inference_accounting_context import (
    current_accounting_scope,
)
from src.api.entities_api.clients.unified_async_client import get_cached_client
from src.api.entities_api.orchestration.workers.base_workers.ergo_base import (
    ErgoBaseWorker,
)


class BedrockErgoWorker(ErgoBaseWorker):
    """Native Bedrock connectivity for the Ergo model family."""

    def _get_client_instance(self, api_key: str | None):
        # The credential is deployment-owned, not part of the request.
        if api_key is not None:
            raise RuntimeError("Inference provider unavailable.")
        scope = current_accounting_scope()
        if (
            scope is None
            or scope.closed
            or scope.identity.provider != "bedrock"
            or scope.durability is None
            or scope.durability.failed
        ):
            raise RuntimeError("Inference provider unavailable.")
        config = BedrockRuntimeConfig.load()
        # The unified transport independently requires opt-in, a committed
        # financial reservation, and durable accounting before dispatch.
        return get_cached_client(
            api_key=config.api_key, base_url=config.base_url, enable_logging=False
        )

    async def _execute_stream_request(self, client, payload: dict):
        return client.stream_chat_completion(**payload)
