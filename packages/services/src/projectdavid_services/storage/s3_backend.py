"""AWS S3 (and S3-compatible) durable storage backend.

Uses the standard AWS credential chain (workload IAM role, IRSA, ECS task
role, EC2 instance profile). Static AWS credentials are never embedded in
application code or configuration. ``boto3`` is imported lazily so local
and sovereign deployments require no AWS dependencies.
"""

from __future__ import annotations

import base64
import hashlib
import os
import tempfile
from pathlib import Path
from typing import Any, Iterator, Optional

from .base import (
    StorageConfigurationError,
    StorageIntegrityError,
    StorageNotFoundError,
    StorageObjectMetadata,
    StorageSizeLimitError,
    StorageUnavailableError,
    compute_file_sha256,
    normalize_storage_key,
)
from .config import StorageConfig

_CHUNK_BYTES = 1024 * 1024
_SHA256_METADATA_KEY = "pd-sha256"


def _error_code(exc: Exception) -> Optional[str]:
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        err = response.get("Error")
        if isinstance(err, dict):
            code = err.get("Code")
            if isinstance(code, str):
                return code
    return None


def _is_not_found(exc: Exception) -> bool:
    code = _error_code(exc)
    return code in ("404", "NoSuchKey", "NotFound")


def _sha256_b64(sha256_hex: str) -> str:
    return base64.b64encode(bytes.fromhex(sha256_hex)).decode("ascii")


def _build_s3_client(config: StorageConfig) -> Any:
    try:
        import boto3
        from botocore.config import Config as BotocoreConfig
    except ImportError as exc:
        raise StorageConfigurationError(
            "STORAGE_BACKEND=s3 requires the optional 'boto3' package."
        ) from exc

    boto_config = BotocoreConfig(
        region_name=config.s3_region,
        connect_timeout=config.s3_connect_timeout,
        read_timeout=config.s3_read_timeout,
        retries={"mode": "standard", "max_attempts": config.s3_max_attempts},
        signature_version="s3v4",
    )
    kwargs: dict[str, Any] = {
        "service_name": "s3",
        "region_name": config.s3_region,
        "config": boto_config,
    }
    if config.s3_endpoint_url:
        kwargs["endpoint_url"] = config.s3_endpoint_url
    return boto3.client(**kwargs)


class S3StorageBackend:
    """Durable object storage backed by AWS S3 (or an S3-compatible endpoint)."""

    backend_name = "s3"

    def __init__(self, config: StorageConfig, *, client: Any = None) -> None:
        if not config.s3_bucket or not config.s3_region:
            raise StorageConfigurationError(
                "S3 backend requires STORAGE_S3_BUCKET and STORAGE_S3_REGION."
            )
        self._config = config
        self._bucket = config.s3_bucket
        self._prefix = config.s3_prefix
        self._hard_delete_versions = config.s3_hard_delete_versions
        self._kms_key_id = config.s3_kms_key_id
        self._client = client if client is not None else _build_s3_client(config)

    def _object_key(self, key: str) -> tuple[str, str]:
        normalized = normalize_storage_key(key)
        full_key = f"{self._prefix}/{normalized}" if self._prefix else normalized
        return normalized, full_key

    def _strip_prefix(self, full_key: str) -> str:
        if not self._prefix:
            return full_key
        prefix_slash = f"{self._prefix}/"
        if full_key.startswith(prefix_slash):
            return full_key[len(prefix_slash) :]
        return full_key

    def _encryption_args(self) -> dict[str, Any]:
        if self._kms_key_id:
            return {
                "ServerSideEncryption": "aws:kms",
                "SSEKMSKeyId": self._kms_key_id,
            }
        return {"ServerSideEncryption": "AES256"}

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
        normalized, full_key = self._object_key(key)
        actual_sha, actual_size = compute_file_sha256(str(src))
        if expected_size is not None and actual_size != expected_size:
            raise StorageIntegrityError("Uploaded file size mismatch.")
        if sha256_hex is not None and actual_sha != sha256_hex.lower():
            raise StorageIntegrityError("Uploaded file checksum mismatch.")

        # Use single PutObject with explicit ChecksumSHA256 for payloads up to 64 MiB
        # (strong end-to-end integrity check); stream larger files via multipart upload.
        extra_args: dict[str, Any] = {
            **self._encryption_args(),
            "Metadata": {_SHA256_METADATA_KEY: actual_sha},
        }
        if content_type:
            extra_args["ContentType"] = content_type

        try:
            if actual_size <= 64 * 1024 * 1024:
                with open(src, "rb") as handle:
                    response = self._client.put_object(
                        Bucket=self._bucket,
                        Key=full_key,
                        Body=handle,
                        ContentLength=actual_size,
                        ChecksumSHA256=_sha256_b64(actual_sha),
                        **extra_args,
                    )
                version_id = (
                    response.get("VersionId") if isinstance(response, dict) else None
                )
            else:
                extra_args["ChecksumAlgorithm"] = "SHA256"
                self._client.upload_file(
                    str(src),
                    self._bucket,
                    full_key,
                    ExtraArgs=extra_args,
                )
                head = self._client.head_object(Bucket=self._bucket, Key=full_key)
                version_id = head.get("VersionId") if isinstance(head, dict) else None
                if int(head.get("ContentLength", -1)) != actual_size:
                    raise StorageIntegrityError(
                        "Remote object size mismatch after upload."
                    )
            return StorageObjectMetadata(
                key=normalized,
                size=actual_size,
                content_type=content_type,
                sha256_hex=actual_sha,
                version_id=version_id,
                storage_system=self.backend_name,
            )
        except StorageIntegrityError:
            raise
        except Exception as exc:
            raise StorageUnavailableError("Failed to upload object to S3.") from exc

    def put_bytes(
        self,
        data: bytes,
        key: str,
        *,
        content_type: Optional[str] = None,
    ) -> StorageObjectMetadata:
        normalized, full_key = self._object_key(key)
        actual_sha = hashlib.sha256(data).hexdigest()
        params: dict[str, Any] = {
            "Bucket": self._bucket,
            "Key": full_key,
            "Body": data,
            "ContentLength": len(data),
            "ChecksumSHA256": _sha256_b64(actual_sha),
            **self._encryption_args(),
            "Metadata": {_SHA256_METADATA_KEY: actual_sha},
        }
        if content_type:
            params["ContentType"] = content_type
        try:
            response = self._client.put_object(**params)
            version_id = (
                response.get("VersionId") if isinstance(response, dict) else None
            )
            return StorageObjectMetadata(
                key=normalized,
                size=len(data),
                content_type=content_type,
                sha256_hex=actual_sha,
                version_id=version_id,
                storage_system=self.backend_name,
            )
        except Exception as exc:
            raise StorageUnavailableError("Failed to upload object to S3.") from exc

    def get_bytes(self, key: str) -> bytes:
        _, full_key = self._object_key(key)
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=full_key)
        except Exception as exc:
            if _is_not_found(exc):
                raise StorageNotFoundError("Object not found in S3.") from exc
            raise StorageUnavailableError("Failed to read object from S3.") from exc
        body = response["Body"]
        try:
            return body.read()
        except Exception as exc:
            raise StorageUnavailableError(
                "Failed to read object stream from S3."
            ) from exc
        finally:
            close = getattr(body, "close", None)
            if callable(close):
                close()

    def get_bytes_bounded(self, key: str, *, max_bytes: int) -> bytes:
        if type(max_bytes) is not int or max_bytes <= 0:  # noqa: E721
            raise ValueError("Invalid storage read limit")
        _, full_key = self._object_key(key)
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=full_key)
        except Exception as exc:
            if _is_not_found(exc):
                raise StorageNotFoundError("Object not found in S3.") from exc
            raise StorageUnavailableError("Failed to read object from S3.") from exc
        content_length = response.get("ContentLength")
        body = response["Body"]
        try:
            if isinstance(content_length, int) and content_length > max_bytes:
                raise StorageSizeLimitError("Storage read exceeds limit")
            data = body.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise StorageSizeLimitError("Storage read exceeds limit")
            return data
        except StorageSizeLimitError:
            raise
        except Exception as exc:
            raise StorageUnavailableError(
                "Failed to read object stream from S3."
            ) from exc
        finally:
            close = getattr(body, "close", None)
            if callable(close):
                close()

    def download_to_path(self, key: str, local_path: str) -> StorageObjectMetadata:
        normalized, full_key = self._object_key(key)
        dest = Path(local_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=full_key)
        except Exception as exc:
            if _is_not_found(exc):
                raise StorageNotFoundError("Object not found in S3.") from exc
            raise StorageUnavailableError("Failed to download object from S3.") from exc
        body = response["Body"]
        digest = hashlib.sha256()
        written = 0
        tmp_path: Optional[str] = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=".pd-dl-", dir=str(dest.parent))
            with os.fdopen(fd, "wb") as dst:
                for chunk in iter(lambda: body.read(_CHUNK_BYTES), b""):
                    dst.write(chunk)
                    digest.update(chunk)
                    written += len(chunk)
                dst.flush()
                os.fsync(dst.fileno())
            expected_length = response.get("ContentLength")
            if isinstance(expected_length, int) and written != expected_length:
                raise StorageIntegrityError("Downloaded object size mismatch.")
            metadata = response.get("Metadata") or {}
            recorded_sha = metadata.get(_SHA256_METADATA_KEY)
            actual_sha = digest.hexdigest()
            if (
                isinstance(recorded_sha, str)
                and recorded_sha
                and recorded_sha.lower() != actual_sha
            ):
                raise StorageIntegrityError("Downloaded object checksum mismatch.")
            os.replace(tmp_path, dest)
            tmp_path = None
            return StorageObjectMetadata(
                key=normalized,
                size=written,
                content_type=response.get("ContentType"),
                sha256_hex=actual_sha,
                version_id=response.get("VersionId"),
                storage_system=self.backend_name,
            )
        except StorageIntegrityError:
            raise
        except Exception as exc:
            raise StorageUnavailableError("Failed to download object from S3.") from exc
        finally:
            close = getattr(body, "close", None)
            if callable(close):
                close()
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
        _, full_key = self._object_key(key)
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=full_key)
        except Exception as exc:
            if _is_not_found(exc):
                raise StorageNotFoundError("Object not found in S3.") from exc
            raise StorageUnavailableError("Failed to stream object from S3.") from exc
        body = response["Body"]

        def _gen() -> Iterator[bytes]:
            try:
                for chunk in iter(lambda: body.read(chunk_size), b""):
                    yield chunk
            except Exception as exc:
                raise StorageUnavailableError(
                    "Failed to stream object from S3."
                ) from exc
            finally:
                close = getattr(body, "close", None)
                if callable(close):
                    close()

        return _gen()

    def head(self, key: str) -> Optional[StorageObjectMetadata]:
        normalized, full_key = self._object_key(key)
        try:
            response = self._client.head_object(Bucket=self._bucket, Key=full_key)
        except Exception as exc:
            if _is_not_found(exc):
                return None
            raise StorageUnavailableError("Failed to stat object in S3.") from exc
        metadata = response.get("Metadata") or {}
        sha256_hex = metadata.get(_SHA256_METADATA_KEY)
        return StorageObjectMetadata(
            key=normalized,
            size=int(response.get("ContentLength", 0)),
            content_type=response.get("ContentType"),
            sha256_hex=sha256_hex if isinstance(sha256_hex, str) else None,
            version_id=response.get("VersionId"),
            storage_system=self.backend_name,
        )

    def exists(self, key: str) -> bool:
        return self.head(key) is not None

    def list_keys(self, prefix: str = "") -> list[str]:
        normalized_prefix = (
            normalize_storage_key(prefix.strip("/")) if prefix.strip("/") else ""
        )
        if self._prefix and normalized_prefix:
            full_prefix = f"{self._prefix}/{normalized_prefix}"
        elif self._prefix:
            full_prefix = f"{self._prefix}/"
        else:
            full_prefix = normalized_prefix

        keys: list[str] = []
        token: Optional[str] = None
        try:
            while True:
                kwargs: dict[str, Any] = {"Bucket": self._bucket, "Prefix": full_prefix}
                if token:
                    kwargs["ContinuationToken"] = token
                page = self._client.list_objects_v2(**kwargs)
                for item in page.get("Contents") or []:
                    full_key = item.get("Key")
                    if isinstance(full_key, str) and not full_key.endswith("/"):
                        keys.append(self._strip_prefix(full_key))
                if not page.get("IsTruncated"):
                    break
                token = page.get("NextContinuationToken")
                if not token:
                    break
        except Exception as exc:
            raise StorageUnavailableError("Failed to list objects in S3.") from exc
        return keys

    def delete(
        self,
        key: str,
        *,
        missing_ok: bool = False,
        purge_versions: Optional[bool] = None,
    ) -> None:
        _, full_key = self._object_key(key)
        should_purge = (
            self._hard_delete_versions if purge_versions is None else purge_versions
        )
        try:
            if not missing_ok and self.head(key) is None:
                raise StorageNotFoundError("Object not found in S3.")
            if should_purge:
                self._delete_all_versions(full_key)
            else:
                self._client.delete_object(Bucket=self._bucket, Key=full_key)
        except (StorageNotFoundError, StorageUnavailableError):
            raise
        except Exception as exc:
            raise StorageUnavailableError("Failed to delete object from S3.") from exc

    def _delete_all_versions(self, full_key: str) -> None:
        """Remove every version and delete marker for an exact key (GDPR erasure)."""
        key_marker: Optional[str] = None
        version_id_marker: Optional[str] = None
        while True:
            kwargs: dict[str, Any] = {"Bucket": self._bucket, "Prefix": full_key}
            if key_marker:
                kwargs["KeyMarker"] = key_marker
            if version_id_marker:
                kwargs["VersionIdMarker"] = version_id_marker
            page = self._client.list_object_versions(**kwargs)
            targets = [
                {"Key": entry["Key"], "VersionId": entry["VersionId"]}
                for entry in (page.get("Versions") or [])
                + (page.get("DeleteMarkers") or [])
                if entry.get("Key") == full_key and entry.get("VersionId")
            ]
            if targets:
                response = self._client.delete_objects(
                    Bucket=self._bucket,
                    Delete={"Objects": targets, "Quiet": True},
                )
                errors = response.get("Errors") if isinstance(response, dict) else None
                if errors:
                    raise StorageUnavailableError(
                        "Failed to purge one or more object versions in S3."
                    )
            if not page.get("IsTruncated"):
                break
            key_marker = page.get("NextKeyMarker")
            version_id_marker = page.get("NextVersionIdMarker")
            if not key_marker:
                break

    def health_check(self) -> bool:
        try:
            self._client.head_bucket(Bucket=self._bucket)
            return True
        except Exception:
            return False

    def close(self) -> None:
        return None
