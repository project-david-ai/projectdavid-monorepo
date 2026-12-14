import os

from src.api.entities_api.clients.unified_async_client import get_cached_client
from src.api.entities_api.orchestration.workers.base_workers.kimi_base import (
    KimiBaseWorker,
)


class HyperbolicKimiWorker(KimiBaseWorker):
    def _get_client_instance(self, api_key: str):
        return get_cached_client(
            api_key=api_key,
            base_url=os.getenv("HYPERBOLIC_BASE_URL"),
            enable_logging=False,
        )

    async def _execute_stream_request(self, client, payload: dict):
        return client.stream_chat_completion(**payload)
