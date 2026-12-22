"""Storage backend abstraction for durable single-file storage.

The local backend uses POSIX filesystem storage with zero AWS dependencies.
The S3 backend lazy-imports boto3 so open-source and sovereign installations
never require AWS packages or credentials.
"""

from .base import (
    StorageBackend,
    StorageConfigurationError,
    StorageError,
    StorageIntegrityError,
    StorageInvalidKeyError,
    StorageNotFoundError,
    StorageObjectMetadata,
    StorageSizeLimitError,
    StorageUnavailableError,
    compute_file_sha256,
    normalize_storage_key,
)
from .config import (
    LEGACY_SAMBA_BACKEND,
    SUPPORTED_STORAGE_BACKENDS,
    StorageConfig,
    load_storage_config,
    validate_storage_configuration,
)
from .factory import check_storage_health, get_storage_backend, resolve_write_backend

__all__ = [
    "LEGACY_SAMBA_BACKEND",
    "SUPPORTED_STORAGE_BACKENDS",
    "StorageBackend",
    "StorageConfig",
    "StorageConfigurationError",
    "StorageError",
    "StorageIntegrityError",
    "StorageInvalidKeyError",
    "StorageNotFoundError",
    "StorageObjectMetadata",
    "StorageSizeLimitError",
    "StorageUnavailableError",
    "check_storage_health",
    "compute_file_sha256",
    "get_storage_backend",
    "load_storage_config",
    "normalize_storage_key",
    "resolve_write_backend",
    "validate_storage_configuration",
]
