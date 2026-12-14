import os

from projectdavid_common.utilities.logging_service import LoggingUtility

from src.api.entities_api.clients.unified_async_client import get_cached_client
from src.api.entities_api.orchestration.workers.base_workers.kimi_base import (
    KimiBaseWorker,
)

LOG = LoggingUtility()


class TogetherKimiWorker(KimiBaseWorker):
    def _normalize_byok_top_p(self, model, top_p):
        # Only this upstream model has a verified [0.95, 1] constraint.
        if model != "moonshotai/Kimi-K3.1-Pro" or top_p is None:
            return top_p
        if (
            isinstance(top_p, bool)
            or not isinstance(top_p, (int, float))
            or not 0 <= top_p <= 1
        ):
            raise ValueError("top_p must be a number within [0, 1]")
        if top_p < 0.95:
            LOG.info(
                "TOGETHER KIMI SAMPLING model=%s requested_top_p=%s effective_top_p=0.95",
                model,
                top_p,
            )
            return 0.95
        return top_p

    def _get_client_instance(self, api_key: str):
        return get_cached_client(
            api_key=api_key,
            base_url=os.getenv("TOGETHER_BASE_URL"),
            enable_logging=False,
        )

    async def _execute_stream_request(self, client, payload: dict):
        return client.stream_chat_completion(**payload)
