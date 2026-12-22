"""Common storage backend contract, error types, and key validation."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Iterator, Optional, Protocol

_INVALID_KEY_CHARS = frozenset(("\\", "*", "?", "\x00", ":", "<", ">", '"'))
_HASH_CHUNK_BYTES = 1024 * 1024


class StorageError(RuntimeError):
    """Base exception for storage backend failures."""


class StorageConfigurationError(StorageError):
    """Invalid or incomplete storage backend configuration."""


class StorageInvalidKeyError(StorageError):
    """Object key/path violates safety or portability constraints."""


class StorageNotFoundError(StorageError):
    """Requested object does not exist in the storage backend."""


class StorageUnavailableError(StorageError):
    """Storage backend could not be reached or failed an operation."""


class StorageSizeLimitError(StorageError):
    """Object read exceeded the caller's bounded byte limit."""


class StorageIntegrityError(StorageError):
    """Stored object size or content digest did not match expectations."""


@dataclass(frozen=True)
class StorageObjectMetadata:
    """Backend-neutral metadata describing a durable stored object."""

    key: str
    size: int
    content_type: Optional[str] = None
    sha256_hex: Optional[str] = None
    version_id: Optional[str] = None
    storage_system: Optional[str] = None


def normalize_storage_key(key: str) -> str:
    """Validate and normalize a relative POSIX object key.

    Rejects absolute paths, traversal segments (``.``/``..``), backslashes,
    wildcards, Windows-reserved separators, and control characters so keys
    remain safe and unambiguous across local POSIX, S3, and legacy Samba.
    """
    if not isinstance(key, str) or not key:
        raise StorageInvalidKeyError("Invalid storage key.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in key):
        raise StorageInvalidKeyError("Invalid storage key.")
    if any(ch in _INVALID_KEY_CHARS for ch in key):
        raise StorageInvalidKeyError("Invalid storage key.")
    if key.startswith("/") or key.endswith("/"):
        raise StorageInvalidKeyError("Invalid storage key.")
    parts = key.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise StorageInvalidKeyError("Invalid storage key.")
    return str(PurePosixPath(*parts))


def compute_file_sha256(path: str) -> tuple[str, int]:
    """Stream a local file and return ``(sha256_hex, byte_size)``."""
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


class StorageBackend(Protocol):
    """Common durable single-file storage contract."""

    backend_name: str

    def put_file(
        self,
        local_path: str,
        key: str,
        *,
        content_type: Optional[str] = None,
        sha256_hex: Optional[str] = None,
        expected_size: Optional[int] = None,
    ) -> StorageObjectMetadata:
        """Persist a local file durably under ``key`` and confirm persistence."""

    def put_bytes(
        self,
        data: bytes,
        key: str,
        *,
        content_type: Optional[str] = None,
    ) -> StorageObjectMetadata:
        """Persist in-memory bytes durably under ``key`` and confirm persistence."""

    def get_bytes(self, key: str) -> bytes:
        """Read the full contents of ``key`` into memory."""

    def get_bytes_bounded(self, key: str, *, max_bytes: int) -> bytes:
        """Read at most ``max_bytes`` from ``key``; fail if the object is larger."""

    def download_to_path(self, key: str, local_path: str) -> StorageObjectMetadata:
        """Atomically stage ``key`` to ``local_path`` on the caller's filesystem."""

    def open_stream(
        self, key: str, *, chunk_size: int = _HASH_CHUNK_BYTES
    ) -> Iterator[bytes]:
        """Yield object contents in bounded chunks."""

    def head(self, key: str) -> Optional[StorageObjectMetadata]:
        """Return object metadata, or ``None`` if absent."""

    def exists(self, key: str) -> bool:
        """Return ``True`` if ``key`` exists in the backend."""

    def list_keys(self, prefix: str = "") -> list[str]:
        """List relative object keys matching ``prefix``."""

    def delete(self, key: str, *, missing_ok: bool = False) -> None:
        """Delete ``key``; raise ``StorageNotFoundError`` if absent and not ``missing_ok``."""

    def health_check(self) -> bool:
        """Verify backend reachability without modifying durable customer data."""

    def close(self) -> None:
        """Release any open transport resources (idempotent)."""
