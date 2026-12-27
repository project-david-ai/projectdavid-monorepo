"""Removing a stored object for good where the API cannot remove its versions (spec 019).

A deployment with workload identities gives the API a role that may delete an object, which in
a versioned bucket only leaves a delete marker, and may not remove a version. The host's purge
service holds that one permission. It removes every version of a key that is already deleted,
of that key alone, and says so only once none remains. ``STORAGE_PURGE_SOCKET`` names the
socket on which it serves this container. Without it, or on another backend, nothing here acts
and the backend erases by its own configuration, as before.
"""

from __future__ import annotations

import json
import os
import socket

PURGE_SOCKET = "STORAGE_PURGE_SOCKET"
VERSIONS_SETTING = "STORAGE_S3_HARD_DELETE_VERSIONS"
TIMEOUT_SECONDS = 120.0
MAX_REPLY = 4096


class StoragePurgeError(RuntimeError):
    """A version of the object may remain: its erasure is not complete."""


def object_present(backend, path: str) -> bool:
    """Whether ``path`` holds an object, asked in a way a role scoped to a prefix may ask.

    To a role that may list only under a prefix, S3 can answer a HEAD of a missing key with 403
    instead of 404, which would read as a failure. A listing under the key itself is allowed to
    such a role and is exact, so S3 is asked that way. It does not show older versions.
    """
    if getattr(backend, "backend_name", None) != "s3":
        return backend.exists(path)
    from projectdavid_services.storage import normalize_storage_key

    return normalize_storage_key(path) in backend.list_keys(path)


def erasing(backend):
    """``backend``, whose deletion also removes every version where a purge service does that."""
    if (
        not os.getenv(PURGE_SOCKET, "").strip()
        or getattr(backend, "backend_name", None) != "s3"
    ):
        return backend
    return _ErasingBackend(backend)


class _ErasingBackend:
    """An S3 backend whose ``delete`` goes through the purge service; all else is the backend's.

    The service removes nothing but an object that is already deleted, and answers for a key
    that was never there as it does for one that is gone, so ``missing_ok`` asks for nothing.
    """

    def __init__(self, backend) -> None:
        self._backend = backend

    def __getattr__(self, name: str):
        return getattr(self._backend, name)

    def delete(
        self, key: str, *, missing_ok: bool = False, purge_versions=None
    ) -> None:
        if purge_versions is False:
            self._backend.delete(key, missing_ok=missing_ok, purge_versions=False)
        else:
            purge_through_service(self._backend, key)


def erase_object(backend, path: str) -> None:
    """Delete ``path`` as an account erasure does: no version of it may remain.

    Versions are removed also where ``STORAGE_S3_HARD_DELETE_VERSIONS`` says nothing; an
    operator who keeps versions on purpose writes ``false``. A store that answers that it has
    no listing of versions keeps none, so the plain deletion is all there is. Any other failure
    raises: an erasure is not reported while a version may remain.
    """
    if getattr(backend, "backend_name", None) != "s3" or _versions_are_kept():
        backend.delete(path, missing_ok=True)
        return
    try:
        backend.delete(path, missing_ok=True, purge_versions=True)
    except Exception as error:
        if _store_error_code(error) != "NotImplemented":
            raise
        backend.delete(path, missing_ok=True, purge_versions=False)


def _versions_are_kept() -> bool:
    return os.getenv(VERSIONS_SETTING, "").strip().lower() in {
        "0",
        "false",
        "no",
        "off",
    }


def _store_error_code(error: BaseException):
    """The code of the store's own answer behind ``error``, where there was one."""
    response = getattr(error.__cause__, "response", None)
    return (response or {}).get("Error", {}).get("Code")


def purge_through_service(backend, path: str) -> bool:
    """Delete ``path`` and have the purge service remove every version of it.

    True once the service has confirmed that no version remains. False, having done nothing,
    where there is no purge service for this backend. Anything else raises: a caller must not
    report an erasure that was not confirmed.
    """
    socket_path = os.getenv(PURGE_SOCKET, "").strip()
    if not socket_path or getattr(backend, "backend_name", None) != "s3":
        return False
    bucket, key = _object_location(path)
    backend.delete(path, missing_ok=True, purge_versions=False)
    _ask_to_purge(socket_path, bucket, key)
    return True


def _object_location(path: str) -> tuple[str, str]:
    """The bucket and the whole object key, as the S3 backend composes it from its settings."""
    from projectdavid_services.storage import load_storage_config, normalize_storage_key

    config = load_storage_config()
    key = normalize_storage_key(path)
    if config.s3_prefix:
        key = f"{config.s3_prefix}/{key}"
    return config.s3_bucket or "", key


def _ask_to_purge(socket_path: str, bucket: str, key: str) -> None:
    request = json.dumps({"bucket": bucket, "key": key}).encode("utf-8") + b"\n"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(TIMEOUT_SECONDS)
            client.connect(socket_path)
            client.sendall(request)
            reply = b""
            while not reply.endswith(b"\n") and len(reply) < MAX_REPLY:
                chunk = client.recv(MAX_REPLY)
                if not chunk:
                    break
                reply += chunk
        answer = json.loads(reply)
    except (OSError, ValueError) as error:
        raise StoragePurgeError("The purge service did not answer.") from error
    if not isinstance(answer, dict) or answer.get("ok") is not True:
        raise StoragePurgeError("The purge service did not confirm the removal.")
