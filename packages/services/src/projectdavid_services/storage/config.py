"""Environment-driven storage configuration with strict startup validation."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional
from urllib.parse import urlparse

from .base import StorageConfigurationError, normalize_storage_key

DEFAULT_STORAGE_BACKEND = "local"
LEGACY_SAMBA_BACKEND = "samba"
SUPPORTED_STORAGE_BACKENDS = frozenset({"local", "s3", LEGACY_SAMBA_BACKEND})
DEFAULT_LOCAL_ROOT = "./shared_data"

_S3_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
_S3_REGION_RE = re.compile(r"^[a-z]{2}(?:-[a-z0-9]+)+-\d+$|^[a-z0-9-]+$")
_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})


def _parse_bool(raw: Optional[str]) -> bool:
    if raw is None:
        return False
    return raw.strip().lower() in _TRUE_VALUES


@dataclass(frozen=True)
class StorageConfig:
    """Validated configuration for durable single-file storage."""

    backend: str = DEFAULT_STORAGE_BACKEND
    local_root: str = DEFAULT_LOCAL_ROOT
    s3_bucket: Optional[str] = None
    s3_prefix: str = ""
    s3_region: Optional[str] = None
    s3_endpoint_url: Optional[str] = None
    s3_allow_insecure_endpoint: bool = False
    s3_hard_delete_versions: bool = False
    s3_kms_key_id: Optional[str] = None
    s3_max_attempts: int = 4
    s3_connect_timeout: int = 5
    s3_read_timeout: int = 30
    smb_server: Optional[str] = None
    smb_share: Optional[str] = None
    smb_username: Optional[str] = None
    smb_password: Optional[str] = None
    smb_port: int = 445


def _validate_s3_prefix(raw_prefix: str) -> str:
    cleaned = raw_prefix.strip().strip("/")
    if not cleaned:
        return ""
    return normalize_storage_key(cleaned)


def _validate_s3_endpoint(url: str, *, allow_insecure: bool) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise StorageConfigurationError(
            "STORAGE_S3_ENDPOINT_URL must be a valid HTTP(S) URL."
        )
    if parsed.scheme == "http" and not allow_insecure:
        raise StorageConfigurationError(
            "STORAGE_S3_ENDPOINT_URL must use https:// "
            "(set STORAGE_S3_ALLOW_INSECURE_ENDPOINT=true only for local testing)."
        )
    return url.rstrip("/")


def load_storage_config(
    env: Optional[Mapping[str, str]] = None,
    *,
    local_root_override: Optional[str] = None,
) -> StorageConfig:
    """Load and validate storage settings without silently falling back to local."""
    source = os.environ if env is None else env

    raw_backend = source.get("STORAGE_BACKEND")
    if raw_backend is None or not raw_backend.strip():
        backend = DEFAULT_STORAGE_BACKEND
    else:
        backend = raw_backend.strip().lower()

    if backend not in SUPPORTED_STORAGE_BACKENDS:
        raise StorageConfigurationError(
            f"Unsupported STORAGE_BACKEND {raw_backend!r}. "
            f"Expected one of: {', '.join(sorted(SUPPORTED_STORAGE_BACKENDS))}."
        )

    if local_root_override is not None:
        local_root = local_root_override
    else:
        local_root = (
            source.get("STORAGE_LOCAL_ROOT")
            or source.get("SHARED_PATH")
            or DEFAULT_LOCAL_ROOT
        )
    local_root = local_root.strip()
    if backend == "local":
        if not local_root:
            raise StorageConfigurationError(
                "STORAGE_LOCAL_ROOT must not be empty when STORAGE_BACKEND=local."
            )
        root_path = Path(local_root)
        if root_path.exists() and not root_path.is_dir():
            raise StorageConfigurationError(
                "STORAGE_LOCAL_ROOT must point to a directory, not a file."
            )

    raw_bucket = (source.get("STORAGE_S3_BUCKET") or "").strip() or None
    raw_region = (source.get("STORAGE_S3_REGION") or "").strip() or None
    raw_prefix = source.get("STORAGE_S3_PREFIX") or ""
    raw_endpoint = (source.get("STORAGE_S3_ENDPOINT_URL") or "").strip() or None
    allow_insecure = _parse_bool(source.get("STORAGE_S3_ALLOW_INSECURE_ENDPOINT"))
    hard_delete_versions = _parse_bool(source.get("STORAGE_S3_HARD_DELETE_VERSIONS"))
    kms_key_id = (source.get("STORAGE_S3_KMS_KEY_ID") or "").strip() or None

    s3_prefix = _validate_s3_prefix(raw_prefix) if raw_prefix.strip() else ""
    s3_endpoint = (
        _validate_s3_endpoint(raw_endpoint, allow_insecure=allow_insecure)
        if raw_endpoint
        else None
    )

    if backend == "s3":
        if not raw_bucket:
            raise StorageConfigurationError(
                "STORAGE_S3_BUCKET is required when STORAGE_BACKEND=s3."
            )
        if not _S3_BUCKET_RE.match(raw_bucket) or ".." in raw_bucket:
            raise StorageConfigurationError("STORAGE_S3_BUCKET is invalid.")
        if not raw_region:
            raise StorageConfigurationError(
                "STORAGE_S3_REGION is required when STORAGE_BACKEND=s3."
            )
        if not _S3_REGION_RE.match(raw_region):
            raise StorageConfigurationError("STORAGE_S3_REGION is invalid.")

    try:
        smb_port = int((source.get("SMBCLIENT_PORT") or "445").strip())
    except ValueError as exc:
        raise StorageConfigurationError("SMBCLIENT_PORT must be an integer.") from exc

    smb_server = (source.get("SMBCLIENT_SERVER") or "").strip() or None
    smb_share = (source.get("SMBCLIENT_SHARE") or "").strip() or None
    smb_username = (source.get("SMBCLIENT_USERNAME") or "").strip() or None
    smb_password = source.get("SMBCLIENT_PASSWORD")

    if backend == LEGACY_SAMBA_BACKEND:
        missing = [
            name
            for name, val in (
                ("SMBCLIENT_SERVER", smb_server),
                ("SMBCLIENT_SHARE", smb_share),
                ("SMBCLIENT_USERNAME", smb_username),
                ("SMBCLIENT_PASSWORD", smb_password),
            )
            if not val
        ]
        if missing:
            raise StorageConfigurationError(
                f"Legacy samba backend requires: {', '.join(missing)}."
            )

    try:
        s3_max_attempts = int((source.get("STORAGE_S3_MAX_ATTEMPTS") or "4").strip())
        s3_connect_timeout = int(
            (source.get("STORAGE_S3_CONNECT_TIMEOUT") or "5").strip()
        )
        s3_read_timeout = int((source.get("STORAGE_S3_READ_TIMEOUT") or "30").strip())
    except ValueError as exc:
        raise StorageConfigurationError(
            "S3 retry/timeout settings must be integers."
        ) from exc
    if s3_max_attempts < 1 or s3_connect_timeout < 1 or s3_read_timeout < 1:
        raise StorageConfigurationError(
            "S3 retry/timeout settings must be positive integers."
        )

    return StorageConfig(
        backend=backend,
        local_root=local_root,
        s3_bucket=raw_bucket,
        s3_prefix=s3_prefix,
        s3_region=raw_region,
        s3_endpoint_url=s3_endpoint,
        s3_allow_insecure_endpoint=allow_insecure,
        s3_hard_delete_versions=hard_delete_versions,
        s3_kms_key_id=kms_key_id,
        s3_max_attempts=s3_max_attempts,
        s3_connect_timeout=s3_connect_timeout,
        s3_read_timeout=s3_read_timeout,
        smb_server=smb_server,
        smb_share=smb_share,
        smb_username=smb_username,
        smb_password=smb_password,
        smb_port=smb_port,
    )


def validate_storage_configuration(
    env: Optional[Mapping[str, str]] = None,
) -> StorageConfig:
    """Validate storage configuration at process startup (fail-closed)."""
    config = load_storage_config(env)
    if config.backend == "s3":
        # Verify the optional S3 dependency is installed before accepting traffic.
        try:
            import boto3  # noqa: F401
        except ImportError as exc:
            raise StorageConfigurationError(
                "STORAGE_BACKEND=s3 requires the optional 'boto3' package."
            ) from exc
    return config
