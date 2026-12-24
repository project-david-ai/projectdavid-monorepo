"""Check the effective Core storage settings without starting containers."""

from __future__ import annotations

import json
import subprocess  # nosec B404
from pathlib import PurePosixPath

BACKENDS = ("samba", "s3", "local")
SHARED = "/app/shared_data"


class StorageError(ValueError):
    """Configuration error safe to display without exposing Compose values."""


def _shared_mount(service):
    return next(
        (v for v in service.get("volumes", []) if v.get("target") == SHARED), {}
    )


def validate_storage(model: dict, expected: str) -> None:
    if expected not in BACKENDS:
        raise StorageError("Invalid storage backend.")
    services = model.get("services", {})
    api = services.get("api", {})
    worker = services.get("ingestion-worker", {})
    env = api.get("environment") or {}
    if env.get("STORAGE_BACKEND") != expected:
        raise StorageError("API STORAGE_BACKEND differs from the selected backend.")

    required = {
        "samba": (
            "SMBCLIENT_SERVER",
            "SMBCLIENT_SHARE",
            "SMBCLIENT_USERNAME",
            "SMBCLIENT_PASSWORD",
        ),
        "s3": ("STORAGE_S3_BUCKET", "STORAGE_S3_REGION"),
        "local": ("STORAGE_LOCAL_ROOT",),
    }
    for key in required[expected]:
        if not (env.get(key) or "").strip():
            raise StorageError(f"Missing {key} for {expected} storage.")

    if "ingestion-worker" in services:
        other = worker.get("environment") or {}
        for key in sorted(set(env) | set(other)):
            shared = key in (
                "STORAGE_BACKEND",
                "STORAGE_LOCAL_ROOT",
                "SHARED_PATH",
            ) or key.startswith(("STORAGE_S3_", "SMBCLIENT_"))
            if shared and env.get(key) != other.get(key):
                raise StorageError(f"API and ingestion-worker disagree on {key}.")

    if expected == "local":
        root = PurePosixPath(env["STORAGE_LOCAL_ROOT"])
        if not root.is_relative_to(SHARED) or ".." in root.parts:
            raise StorageError(f"STORAGE_LOCAL_ROOT must be under {SHARED}.")
        source = _shared_mount(api)
        if not source.get("source") or source.get("read_only"):
            raise StorageError(f"API requires writable storage at {SHARED}.")
        if "ingestion-worker" in services:
            reader = _shared_mount(worker)
            if (
                not reader.get("read_only")
                or reader.get("type") != source.get("type")
                or reader.get("source") != source["source"]
            ):
                raise StorageError(
                    f"Mount the API data source read-only at {SHARED} in ingestion-worker."
                )


def check_storage(compose_args: list[str], expected: str | None) -> None:
    if expected not in BACKENDS:
        raise StorageError(
            "Set STORAGE_BACKEND in the runtime .env to samba, s3 or local."
        )
    # The rendered model may contain secrets. Never log stdout or stderr.
    try:
        result = subprocess.run(  # nosec B603 B607
            ["docker", "compose", *compose_args, "config", "--format", "json"],
            capture_output=True,
            timeout=45,
            check=True,
        )
        model = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise StorageError("Cannot render Compose for storage validation.") from None
    validate_storage(model, expected)
