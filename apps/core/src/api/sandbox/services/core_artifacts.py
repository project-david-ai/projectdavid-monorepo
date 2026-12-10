"""Server-to-server sandbox admission and owner-scoped artifact upload."""

import hashlib
import mimetypes
import os
import stat
import tempfile
from dataclasses import dataclass, field

import httpx


def _connection():
    key = os.getenv("ADMIN_API_KEY")
    if not key:
        raise RuntimeError("Sandbox service credentials unavailable.")
    base = os.getenv("SANDBOX_API_BASE_URL", "http://fastapi_cosmic_catalyst:9000")
    return httpx.AsyncClient(
        base_url=base.rstrip("/"),
        headers={"X-API-Key": key},
        timeout=httpx.Timeout(60, connect=5),
        follow_redirects=False,
        trust_env=False,
    )


def _ensure_directory(path: str) -> None:
    os.makedirs(path, mode=0o700, exist_ok=True)
    if not stat.S_ISDIR(os.lstat(path).st_mode):
        raise RuntimeError("Unexpected workspace path type.")


def create_workspace(base_dir: str, owner_id: str, *, run_id: str | None = None) -> str:
    """Keep new execution files under an account-specific, non-user-controlled path."""
    if not owner_id:
        raise RuntimeError("Sandbox workspace owner is required.")
    owner_hash = hashlib.sha256(owner_id.encode("utf-8")).hexdigest()
    account_dir = os.path.join(base_dir, owner_hash)
    _ensure_directory(base_dir)
    _ensure_directory(account_dir)
    if run_id is None:
        return tempfile.mkdtemp(prefix="execution-", dir=account_dir)
    if not isinstance(run_id, str) or not run_id:
        raise RuntimeError("Sandbox workspace Run is required.")
    run_dir = os.path.join(
        account_dir, "run-" + hashlib.sha256(run_id.encode("utf-8")).hexdigest()
    )
    _ensure_directory(run_dir)
    workspace = os.path.join(run_dir, "files")
    _ensure_directory(workspace)
    os.utime(run_dir, None, follow_symlinks=False)
    return workspace


@dataclass(frozen=True)
class SandboxAdmission:
    owner_id: str
    artifact_upload_token: str | None = field(default=None, repr=False)
    run_id: str | None = None


async def admit_session_context(
    token: str, *, mode: str, room=None, role="executor"
) -> SandboxAdmission:
    async with _connection() as client:
        response = await client.post(
            "/v1/internal/sandbox/admission",
            json={"token": token, "mode": mode, "room": room, "role": role},
        )
        response.raise_for_status()
        result = response.json()
        owner = result["owner_id"]
        if not isinstance(owner, str) or not owner:
            raise RuntimeError("Sandbox admission did not return an owner.")
        upload_token = result.get("artifact_upload_token")
        if "artifact_upload_token" in result and (
            mode != "execute" or not isinstance(upload_token, str) or not upload_token
        ):
            raise RuntimeError("Invalid execution artifact capability.")
        run_id = result.get("run_id")
        if run_id is not None and (
            mode != "execute" or not isinstance(run_id, str) or not run_id
        ):
            raise RuntimeError("Invalid sandbox admission Run.")
        if upload_token is not None and run_id is None:
            raise RuntimeError("Execution artifact capability requires a Run.")
        return SandboxAdmission(
            owner_id=owner, artifact_upload_token=upload_token, run_id=run_id
        )


async def admit_session(token: str, *, mode: str, room=None, role="executor") -> str:
    admission = await admit_session_context(token, mode=mode, room=room, role=role)
    return admission.owner_id


async def upload_artifact(
    owner_id: str, filename: str, path: str, *, upload_token: str | None = None
) -> dict:
    if not owner_id:
        raise RuntimeError("Sandbox artifact owner is required.")
    # Avoid following an artifact symlink outside the execution directory.
    fd = os.open(
        path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    )
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Sandbox artifact is not a regular file.")
        async with _connection() as client:
            endpoint = "/v1/internal/sandbox/artifacts"
            data = {"owner_id": owner_id}
            if upload_token is not None:
                if not isinstance(upload_token, str) or not upload_token:
                    raise ValueError("Invalid execution artifact capability.")
                endpoint = "/v1/internal/sandbox/execution-artifacts"
                data = {"upload_token": upload_token}
            response = await client.post(
                endpoint,
                data=data,
                files={
                    "file": (
                        filename,
                        stream,
                        mimetypes.guess_type(filename)[0] or "application/octet-stream",
                    )
                },
            )
            response.raise_for_status()
            return response.json()


async def verify_pending_erasure(owner_id: str) -> None:
    async with _connection() as client:
        response = await client.post(
            "/v1/internal/sandbox/erasure-pending", json={"owner_id": owner_id}
        )
        response.raise_for_status()
        ack = response.json()
        if (
            not isinstance(ack, dict)
            or ack.get("owner_id") != owner_id
            or ack.get("pending") is not True
        ):
            raise RuntimeError("Pending erasure not confirmed.")
