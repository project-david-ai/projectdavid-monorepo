"""Kimi model family; preserve Qwen-compatible BYOK behaviour."""

from src.api.entities_api.orchestration.workers.base_workers.qwen_base import (
    QwenBaseWorker,
)


class KimiBaseWorker(QwenBaseWorker):
    """Family-specific extension point using the established inference lifecycle."""
