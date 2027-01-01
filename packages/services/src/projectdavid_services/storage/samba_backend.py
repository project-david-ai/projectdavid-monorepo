"""Legacy Samba storage adapter for reading and retiring migrated rows."""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path, PurePosixPath
from typing import Callable, Iterator, Optional

from .base import (
    StorageNotFoundError,
    StorageObjectMetadata,
    StorageSizeLimitError,
    StorageUnavailableError,
    compute_file_sha256,
    normalize_storage_key,
)

_CHUNK_BYTES = 1024 * 1024


class SambaStorageBackend:
    """Compatibility wrapper around ``SambaClient`` for ``storage_system='samba'``."""

    backend_name = "samba"

    def __init__(
        self,
        *,
        client: object = None,
        client_factory: Optional[Callable[[], object]] = None,
        owns_client: Optional[bool] = None,
    ) -> None:
        self._client = client
        self._client_factory = client_factory
        self._owns_client = (client is None) if owns_client is None else owns_client

    def _get_client(self):
        if self._client is None:
            if self._client_factory is not None:
                self._client = self._client_factory()
            else:
                from ..utilities.samba_client import SambaClient

                self._client = SambaClient(
                    os.getenv("SMBCLIENT_SERVER"),
                    os.getenv("SMBCLIENT_SHARE"),
                    os.getenv("SMBCLIENT_USERNAME"),
                    os.getenv("SMBCLIENT_PASSWORD"),
                    port=int(os.getenv("SMBCLIENT_PORT", "445")),
                )
            self._owns_client = True
        return self._client

    def put_file(
        self,
        local_path: str,
        key: str,
        *,
        content_type: Optional[str] = None,
        sha256_hex: Optional[str] = None,
        expected_size: Optional[int] = None,
    ) -> StorageObjectMetadata:
        normalized = normalize_storage_key(key)
        actual_sha, actual_size = compute_file_sha256(local_path)
        client = self._get_client()
        result = client.upload_file(local_path, normalized)
        if result is False:
            raise StorageUnavailableError("Failed to upload file to Samba.")
        return StorageObjectMetadata(
            key=normalized,
            size=actual_size,
            content_type=content_type,
            sha256_hex=actual_sha,
            storage_system=self.backend_name,
        )

    def put_bytes(
        self,
        data: bytes,
        key: str,
        *,
        content_type: Optional[str] = None,
    ) -> StorageObjectMetadata:
        normalized = normalize_storage_key(key)
        with tempfile.TemporaryDirectory(prefix="pd-smb-") as tmp_dir:
            tmp_file = os.path.join(tmp_dir, "payload")
            with open(tmp_file, "wb") as handle:
                handle.write(data)
            return self.put_file(tmp_file, normalized, content_type=content_type)

    def get_bytes(self, key: str) -> bytes:
        normalized = normalize_storage_key(key)
        return self._get_client().download_file_to_bytes(normalized)

    def get_bytes_bounded(self, key: str, *, max_bytes: int) -> bytes:
        if type(max_bytes) is not int or max_bytes <= 0:  # noqa: E721
            raise ValueError("Invalid storage read limit")
        normalized = normalize_storage_key(key)
        try:
            return self._get_client().download_file_to_bytes_bounded(
                normalized, max_bytes=max_bytes
            )
        except ValueError as exc:
            if "exceeds limit" in str(exc):
                raise StorageSizeLimitError(str(exc)) from exc
            raise

    def download_to_path(self, key: str, local_path: str) -> StorageObjectMetadata:
        normalized = normalize_storage_key(key)
        dest = Path(local_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp_path: Optional[str] = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=".pd-dl-", dir=str(dest.parent))
            os.close(fd)
            self._get_client().download_file(normalized, tmp_path)
            sha256_hex, size = compute_file_sha256(tmp_path)
            os.replace(tmp_path, dest)
            tmp_path = None
            return StorageObjectMetadata(
                key=normalized,
                size=size,
                sha256_hex=sha256_hex,
                storage_system=self.backend_name,
            )
        finally:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    def open_stream(
        self, key: str, *, chunk_size: int = _CHUNK_BYTES
    ) -> Iterator[bytes]:
        if type(chunk_size) is not int or chunk_size <= 0:  # noqa: E721
            raise ValueError("Invalid chunk size")
        data = self.get_bytes(key)

        def _gen() -> Iterator[bytes]:
            for offset in range(0, len(data), chunk_size):
                yield data[offset : offset + chunk_size]

        return _gen()

    def _split_parent(self, normalized: str) -> tuple[str, str]:
        posix = PurePosixPath(normalized)
        parent = "" if posix.parent == PurePosixPath(".") else str(posix.parent)
        return parent, posix.name

    def exists(self, key: str) -> bool:
        normalized = normalize_storage_key(key)
        parent, name = self._split_parent(normalized)
        return any(
            item.casefold() == name.casefold()
            for item in self._get_client().list_files(parent)
        )

    def head(self, key: str) -> Optional[StorageObjectMetadata]:
        normalized = normalize_storage_key(key)
        if not self.exists(normalized):
            return None
        data = self.get_bytes(normalized)
        return StorageObjectMetadata(
            key=normalized,
            size=len(data),
            sha256_hex=hashlib.sha256(data).hexdigest(),
            storage_system=self.backend_name,
        )

    def list_keys(self, prefix: str = "") -> list[str]:
        normalized = (
            normalize_storage_key(prefix.strip("/")) if prefix.strip("/") else ""
        )
        items = self._get_client().list_files(normalized)
        if not normalized:
            return list(items)
        return [f"{normalized}/{name}" for name in items]

    def delete(self, key: str, *, missing_ok: bool = False) -> None:
        normalized = normalize_storage_key(key)
        client = self._get_client()
        if missing_ok:
            try:
                client.delete_file(normalized, missing_ok=True)
                return
            except TypeError:
                if not self.exists(normalized):
                    return
                client.delete_file(normalized)
                return
        if not self.exists(normalized):
            raise StorageNotFoundError("Object not found on Samba share.")
        client.delete_file(normalized)

    def health_check(self) -> bool:
        try:
            self._get_client().list_files("")
            return True
        except Exception:
            return False

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            conn = getattr(self._client, "conn", None)
            if conn is not None:
                close = getattr(conn, "close", None)
                if callable(close):
                    close()
            self._client = None
