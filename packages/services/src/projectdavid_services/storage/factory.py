"""Factory helpers resolving configured and per-row storage backends."""

from __future__ import annotations

from typing import Callable, Optional

from .base import StorageBackend, StorageConfigurationError
from .config import LEGACY_SAMBA_BACKEND, StorageConfig, load_storage_config
from .local_backend import LocalStorageBackend
from .s3_backend import S3StorageBackend
from .samba_backend import SambaStorageBackend


def get_storage_backend(
    storage_system: Optional[str] = None,
    *,
    config: Optional[StorageConfig] = None,
    local_root_override: Optional[str] = None,
    samba_client_factory: Optional[Callable[[], object]] = None,
) -> StorageBackend:
    """Instantiate the backend for ``storage_system`` (or the configured default).

    Never silently falls back to local storage when an unknown or misconfigured
    backend is requested.
    """
    resolved_config = (
        config
        if config is not None
        else load_storage_config(local_root_override=local_root_override)
    )
    target = (storage_system or resolved_config.backend).strip().lower()

    if target == "local":
        return LocalStorageBackend(resolved_config.local_root)
    if target == "s3":
        if not resolved_config.s3_bucket or not resolved_config.s3_region:
            raise StorageConfigurationError(
                "STORAGE_S3_BUCKET and STORAGE_S3_REGION are required for s3 storage."
            )
        return S3StorageBackend(resolved_config)
    if target == LEGACY_SAMBA_BACKEND:
        return SambaStorageBackend(client_factory=samba_client_factory)

    raise StorageConfigurationError(f"Unsupported storage system {storage_system!r}.")


def resolve_write_backend(
    config: Optional[StorageConfig] = None,
    *,
    local_root_override: Optional[str] = None,
    samba_client_factory: Optional[Callable[[], object]] = None,
) -> StorageBackend:
    """Return the active write backend dictated by ``STORAGE_BACKEND``."""
    resolved_config = (
        config
        if config is not None
        else load_storage_config(local_root_override=local_root_override)
    )
    return get_storage_backend(
        resolved_config.backend,
        config=resolved_config,
        samba_client_factory=samba_client_factory,
    )


def check_storage_health(
    *,
    config: Optional[StorageConfig] = None,
) -> tuple[bool, str]:
    """Check reachability of the configured active storage backend."""
    resolved_config = config if config is not None else load_storage_config()
    backend = resolve_write_backend(resolved_config)
    try:
        return bool(backend.health_check()), resolved_config.backend
    finally:
        backend.close()
