"""POSIX filesystem storage backend for local, self-hosted, and sovereign installs."""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import Iterator, Optional

from .base import (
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

_CHUNK_BYTES = 1024 * 1024
#: A stored object is its writer's and its writer's group's: the ingestion worker of the shipped
#: stack reads the API's uploads as a member of that group, and no other user can (INV-KNW-18).
#: ``mkstemp`` would leave the file readable by its writer alone.
_STORED_MODE = 0o640


def _share_with_group(path: str) -> None:
    """Best effort: a filesystem without POSIX modes keeps its own."""
    try:
        os.chmod(path, _STORED_MODE)
    except OSError:
        pass


def _fsync_directory(directory: Path) -> None:
    """Best-effort directory fsync (POSIX); ignored on platforms without dir fds."""
    flags = getattr(os, "O_RDONLY", 0)
    if not hasattr(os, "O_DIRECTORY"):
        return
    flags |= os.O_DIRECTORY
    try:
        fd = os.open(str(directory), flags)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


class LocalStorageBackend:
    """Durable POSIX backend storing objects under ``STORAGE_LOCAL_ROOT``.

    Writes use a same-directory temp file + ``fsync`` + ``os.replace`` so
    readers never observe truncated or half-written objects. No AWS packages
    or credentials are required.
    """

    backend_name = "local"

    def __init__(self, root: str) -> None:
        if not isinstance(root, str) or not root.strip():
            raise StorageUnavailableError("Local storage root is not configured.")
        self._root_raw = Path(root)

    @property
    def root(self) -> Path:
        return self._root_raw.resolve()

    def _require_root(self) -> Path:
        root = self.root
        if not root.is_dir():
            raise StorageUnavailableError("Local storage root is unavailable.")
        return root

    def _resolve_key(self, key: str, *, require_root: bool = True) -> tuple[str, Path]:
        normalized = normalize_storage_key(key)
        root = self._require_root() if require_root else self.root
        candidate = root / Path(*normalized.split("/"))
        # Reject symlink hops anywhere inside the root.
        resolved = candidate.resolve()
        if resolved == root or not resolved.is_relative_to(root):
            raise StorageInvalidKeyError("Storage key escapes local root.")
        return normalized, resolved

    def _ensure_parent(self, target: Path) -> None:
        root = self.root
        if root.exists() and not root.is_dir():
            raise StorageUnavailableError("Local storage root is not a directory.")
        root.mkdir(parents=True, exist_ok=True)
        parent = target.parent
        parent.mkdir(parents=True, exist_ok=True)
        if not parent.resolve().is_relative_to(root):
            raise StorageInvalidKeyError("Storage key escapes local root.")

    def put_file(
        self,
        local_path: str,
        key: str,
        *,
        content_type: Optional[str] = None,
        sha256_hex: Optional[str] = None,
        expected_size: Optional[int] = None,
    ) -> StorageObjectMetadata:
        src = Path(local_path)
        if not src.is_file():
            raise FileNotFoundError(f"Local source file not found: {local_path}")
        normalized, target = self._resolve_key(key, require_root=False)
        self._ensure_parent(target)
        digest = hashlib.sha256()
        written = 0
        tmp_path: Optional[str] = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=".pd-stage-", dir=str(target.parent))
            with os.fdopen(fd, "wb") as dst, open(src, "rb") as source:
                _share_with_group(tmp_path)
                for chunk in iter(lambda: source.read(_CHUNK_BYTES), b""):
                    dst.write(chunk)
                    digest.update(chunk)
                    written += len(chunk)
                dst.flush()
                os.fsync(dst.fileno())
            actual_sha = digest.hexdigest()
            if expected_size is not None and written != expected_size:
                raise StorageIntegrityError("Uploaded file size mismatch.")
            if sha256_hex is not None and actual_sha != sha256_hex.lower():
                raise StorageIntegrityError("Uploaded file checksum mismatch.")
            os.replace(tmp_path, target)
            tmp_path = None
            _fsync_directory(target.parent)
            return StorageObjectMetadata(
                key=normalized,
                size=written,
                content_type=content_type,
                sha256_hex=actual_sha,
                storage_system=self.backend_name,
            )
        except (StorageInvalidKeyError, StorageIntegrityError, StorageUnavailableError):
            raise
        except OSError as exc:
            raise StorageUnavailableError(
                "Failed to write object to local storage."
            ) from exc
        finally:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    def put_bytes(
        self,
        data: bytes,
        key: str,
        *,
        content_type: Optional[str] = None,
    ) -> StorageObjectMetadata:
        normalized, target = self._resolve_key(key, require_root=False)
        self._ensure_parent(target)
        actual_sha = hashlib.sha256(data).hexdigest()
        tmp_path: Optional[str] = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=".pd-stage-", dir=str(target.parent))
            with os.fdopen(fd, "wb") as dst:
                _share_with_group(tmp_path)
                dst.write(data)
                dst.flush()
                os.fsync(dst.fileno())
            os.replace(tmp_path, target)
            tmp_path = None
            _fsync_directory(target.parent)
            return StorageObjectMetadata(
                key=normalized,
                size=len(data),
                content_type=content_type,
                sha256_hex=actual_sha,
                storage_system=self.backend_name,
            )
        except OSError as exc:
            raise StorageUnavailableError(
                "Failed to write object to local storage."
            ) from exc
        finally:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    def get_bytes(self, key: str) -> bytes:
        _, target = self._resolve_key(key)
        if not target.is_file():
            raise StorageNotFoundError("Object not found in local storage.")
        try:
            return target.read_bytes()
        except OSError as exc:
            raise StorageUnavailableError(
                "Failed to read object from local storage."
            ) from exc

    def get_bytes_bounded(self, key: str, *, max_bytes: int) -> bytes:
        if type(max_bytes) is not int or max_bytes <= 0:  # noqa: E721
            raise ValueError("Invalid storage read limit")
        _, target = self._resolve_key(key)
        if not target.is_file():
            raise StorageNotFoundError("Object not found in local storage.")
        try:
            with open(target, "rb") as handle:
                data = handle.read(max_bytes + 1)
        except OSError as exc:
            raise StorageUnavailableError(
                "Failed to read object from local storage."
            ) from exc
        if len(data) > max_bytes:
            raise StorageSizeLimitError("Storage read exceeds limit")
        return data

    def download_to_path(self, key: str, local_path: str) -> StorageObjectMetadata:
        normalized, target = self._resolve_key(key)
        if not target.is_file():
            raise StorageNotFoundError("Object not found in local storage.")
        dest = Path(local_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        written = 0
        tmp_path: Optional[str] = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=".pd-dl-", dir=str(dest.parent))
            with open(target, "rb") as src, os.fdopen(fd, "wb") as dst:
                for chunk in iter(lambda: src.read(_CHUNK_BYTES), b""):
                    dst.write(chunk)
                    digest.update(chunk)
                    written += len(chunk)
                dst.flush()
                os.fsync(dst.fileno())
            os.replace(tmp_path, dest)
            tmp_path = None
            return StorageObjectMetadata(
                key=normalized,
                size=written,
                sha256_hex=digest.hexdigest(),
                storage_system=self.backend_name,
            )
        except OSError as exc:
            raise StorageUnavailableError(
                "Failed to download object from local storage."
            ) from exc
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
        _, target = self._resolve_key(key)
        if not target.is_file():
            raise StorageNotFoundError("Object not found in local storage.")

        def _gen() -> Iterator[bytes]:
            try:
                with open(target, "rb") as handle:
                    for chunk in iter(lambda: handle.read(chunk_size), b""):
                        yield chunk
            except OSError as exc:
                raise StorageUnavailableError(
                    "Failed to stream object from local storage."
                ) from exc

        return _gen()

    def head(self, key: str) -> Optional[StorageObjectMetadata]:
        normalized, target = self._resolve_key(key)
        if not target.exists():
            return None
        if not target.is_file():
            raise StorageUnavailableError("Stored path is not a regular file.")
        sha256_hex, size = compute_file_sha256(str(target))
        return StorageObjectMetadata(
            key=normalized,
            size=size,
            sha256_hex=sha256_hex,
            storage_system=self.backend_name,
        )

    def exists(self, key: str) -> bool:
        _, target = self._resolve_key(key)
        if not target.exists():
            return False
        if not target.is_file():
            raise StorageUnavailableError("Stored path is not a regular file.")
        return True

    def list_keys(self, prefix: str = "") -> list[str]:
        root = self._require_root()
        normalized_prefix = (
            normalize_storage_key(prefix.strip("/")) if prefix.strip("/") else ""
        )
        results: list[str] = []
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(root).as_posix()
            if path.name.startswith(".pd-stage-") or path.name.startswith(".pd-dl-"):
                continue
            if normalized_prefix and not (
                rel == normalized_prefix
                or rel.startswith(normalized_prefix + "/")
                or rel.startswith(normalized_prefix)
            ):
                continue
            results.append(rel)
        return results

    def delete(self, key: str, *, missing_ok: bool = False) -> None:
        _, target = self._resolve_key(key)
        if target.is_dir():
            raise StorageUnavailableError("Refusing to delete a directory.")
        if not target.exists():
            if missing_ok:
                return
            raise StorageNotFoundError("Object not found in local storage.")
        try:
            target.unlink(missing_ok=missing_ok)
            _fsync_directory(target.parent)
        except OSError as exc:
            raise StorageUnavailableError(
                "Failed to delete object from local storage."
            ) from exc

    def health_check(self) -> bool:
        try:
            root = self._require_root()
            return os.access(str(root), os.R_OK | os.W_OK)
        except StorageError:
            return False

    def close(self) -> None:
        return None
