import base64
import hashlib
import hmac
import io
import os
import re
import shutil
import tempfile
from datetime import datetime
from typing import Callable, Iterator, Optional, Tuple
from urllib.parse import urlencode

from fastapi import HTTPException
from projectdavid_common import UtilsInterface, ValidationInterface
from projectdavid_common.constants.mime_types import SUPPORTED_MIME_TYPES, get_mime_type
from projectdavid_common.utilities.logging_service import LoggingUtility
from projectdavid_orm import File, FileStorage, User
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..storage import (
    StorageBackend,
    compute_file_sha256,
    get_storage_backend,
    load_storage_config,
)
from ..storage.samba_backend import SambaStorageBackend
from ..utilities.samba_client import SambaClient

logging_utility = LoggingUtility()

#: What of a file's name goes into its storage key: the characters that every file system and
#: share takes, and no more of them than it takes.
_NOT_IN_A_KEY = re.compile(r"[^A-Za-z0-9._-]+")
_KEY_NAME_CHARS = 100


#: What one upload and one owner may store, where the operator sets nothing else.
DEFAULT_MAX_UPLOAD_BYTES = 500 * 1024 * 1024
DEFAULT_MAX_OWNER_FILES = 10_000
DEFAULT_MAX_OWNER_BYTES = 10 * 1024**3


def _limit(name: str, default: int) -> int:
    value = os.getenv(name, "").strip()
    return int(value) if value.isdigit() and int(value) > 0 else default


def _key_name(filename: str) -> str:
    """The end of a name, safe to store under (specs/008-knowledge, FR-009)."""
    return _NOT_IN_A_KEY.sub("_", filename)[-_KEY_NAME_CHARS:]


validator = ValidationInterface()

# The longest lifetime a signed download link may be given: one day. Core's signed-url route
# applies the same bound when it mints links, so the two signers stay in step.
MAX_SIGNED_URL_LIFETIME_SECONDS = 86_400
_DOWNLOAD_PATH = "/v1/files/download"


class FileService:

    def __init__(self, db: Session, storage_backend: Optional[StorageBackend] = None):
        self.identifier_service = UtilsInterface.IdentifierService()
        self.db = db
        self.storage_config = load_storage_config()
        self.storage_backend = storage_backend
        self.samba_client = None

    def _samba_client_factory(self):
        return SambaClient(
            os.getenv("SMBCLIENT_SERVER"),
            os.getenv("SMBCLIENT_SHARE"),
            os.getenv("SMBCLIENT_USERNAME"),
            os.getenv("SMBCLIENT_PASSWORD"),
            port=int(os.getenv("SMBCLIENT_PORT", "445")),
        )

    def _resolve_write_backend(self) -> StorageBackend:
        backend = getattr(self, "storage_backend", None)
        if backend is not None:
            return backend
        legacy_client = getattr(self, "samba_client", None)
        if legacy_client is not None:
            return SambaStorageBackend(client=legacy_client, owns_client=False)
        config = getattr(self, "storage_config", None) or load_storage_config()
        return get_storage_backend(
            config.backend,
            config=config,
            samba_client_factory=self._samba_client_factory,
        )

    def _backend_for(self, storage_system: Optional[str]) -> StorageBackend:
        target = (storage_system or "samba").strip().lower()
        backend = getattr(self, "storage_backend", None)
        if backend is not None and backend.backend_name == target:
            return backend
        if target == "samba":
            legacy_client = getattr(self, "samba_client", None)
            if legacy_client is not None:
                return SambaStorageBackend(client=legacy_client, owns_client=False)
        config = getattr(self, "storage_config", None) or load_storage_config()
        return get_storage_backend(
            target,
            config=config,
            samba_client_factory=self._samba_client_factory,
        )

    # ──────────────────────────────────────────────────────────────────
    # Internal ownership helper
    # ──────────────────────────────────────────────────────────────────

    @staticmethod
    def _owned_by(file_record: Optional[File], user_id: str) -> Optional[File]:
        """
        The file record for its owner; None for a missing record and for anyone else's.

        A file is never shared, and we never confirm that it exists to a caller who
        does not own it (INV-IAM-08): every read and change treats another tenant's file
        exactly like a missing one, through the missing-file branch of its own method, so
        the two cannot be told apart by status, by text or by return value.
        """
        if file_record is None or file_record.user_id != user_id:
            return None
        return file_record

    def _live_file(self, file_id: str) -> Optional[File]:
        """
        The file row, or None when it does not exist or has been soft-deleted.
        Every read path goes through here, so a soft-deleted file is unreadable
        everywhere (INV-KNW-02). Hard deletion is the one operation that still
        reaches soft-deleted rows: it is how their bytes are finally removed.
        """
        return (
            self.db.query(File)
            .filter(File.id == file_id, File.deleted_at.is_(None))
            .first()
        )

    # ──────────────────────────────────────────────────────────────────
    # Validation helpers
    # ──────────────────────────────────────────────────────────────────

    def validate_file_type(self, filename: str, content_type: str = None) -> str:
        mime_type = get_mime_type(filename)

        # 1. Check if the extension is supported at all
        if not mime_type:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file type: {os.path.splitext(filename)[1].lower()}. "
                f"Supported types: {list(SUPPORTED_MIME_TYPES.keys())}",
            )

        # 2. Relaxed Mismatch Check
        # If the client sends a specific type, it MUST match the extension...
        # UNLESS the client sends 'application/octet-stream' (the universal fallback).
        if content_type and content_type != mime_type:
            if content_type != "application/octet-stream":
                raise HTTPException(
                    status_code=400,
                    detail=f"Content type mismatch: expected {mime_type}, got {content_type}",
                )

        return mime_type

    def validate_user(self, user_id: str) -> User:
        user = self.db.query(User).filter(User.id == user_id).first()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        return user

    # ──────────────────────────────────────────────────────────────────
    # Upload  (user_id always comes from the auth token in the router)
    # ──────────────────────────────────────────────────────────────────

    def upload_file(
        self,
        file,
        request,
        *,
        before_commit: Optional[Callable[[Session, File], None]] = None,
    ) -> File:
        """Persist a file and optionally stage related records atomically.

        The trusted caller's hook receives this session and the flushed File.
        It may validate and stage database rows, but must not commit, roll back,
        close the session, or perform external side effects. FileService owns
        the transaction. Existing callers need not supply a hook.
        """
        remote_path = None
        upload_attempted = False
        commit_attempted = False
        write_backend = None
        try:
            filename = file.filename
            if (
                not isinstance(filename, str)
                or not filename
                or filename in {".", ".."}
                or "/" in filename
                or "\\" in filename
                or any(ord(char) < 32 or ord(char) == 127 for char in filename)
            ):
                raise HTTPException(status_code=400, detail="Invalid filename.")
            if len(filename) > File.filename.type.length:
                raise HTTPException(status_code=400, detail="Filename too long.")
            mime_type = self.validate_file_type(
                filename, getattr(file, "content_type", None)
            )
            write_backend = self._resolve_write_backend()
            # Never use the caller's filename as a local temporary path.
            with tempfile.TemporaryDirectory(prefix="pd-upload-") as temp_dir:
                temp_file_path = os.path.join(temp_dir, "payload")
                with open(temp_file_path, "wb") as f:
                    file.file.seek(0)
                    shutil.copyfileobj(file.file, f)
                sha256_hex, file_size = compute_file_sha256(temp_file_path)
                self._require_room(request.user_id, file_size)
                file_metadata = File(
                    id=self.identifier_service.generate_file_id(),
                    object="file",
                    bytes=file_size,
                    created_at=datetime.now(),
                    expires_at=None,
                    filename=filename,
                    purpose=request.purpose,
                    user_id=request.user_id,
                    mime_type=mime_type,
                )
                self.db.add(file_metadata)
                self.db.flush()
                remote_path = f"{file_metadata.id}_{_key_name(filename)}"
                self.db.add(
                    FileStorage(
                        file_id=file_metadata.id,
                        storage_system=write_backend.backend_name,
                        storage_path=remote_path,
                        is_primary=True,
                        created_at=datetime.now(),
                    )
                )
                if before_commit is not None:
                    before_commit(self.db, file_metadata)
                # Detect database constraint failures before writing to storage.
                self.db.flush()
                upload_attempted = True
                write_backend.put_file(
                    temp_file_path,
                    remote_path,
                    content_type=mime_type,
                    sha256_hex=sha256_hex,
                    expected_size=file_size,
                )
            commit_attempted = True
            self.db.commit()
            self.db.refresh(file_metadata)
            return file_metadata
        except Exception as exc:
            self.db.rollback()
            if upload_attempted and not commit_attempted and write_backend is not None:
                try:
                    legacy_client = getattr(self, "samba_client", None)
                    if (
                        write_backend.backend_name == "samba"
                        and legacy_client is not None
                    ):
                        legacy_client.delete_file(remote_path)
                    else:
                        write_backend.delete(remote_path, missing_ok=True)
                except Exception:
                    logging_utility.error("Failed to clean up incomplete file upload.")
            elif commit_attempted:
                # A failed commit acknowledgment may conceal a successful commit.
                # Do not delete bytes that a committed File might reference.
                logging_utility.error(
                    "File upload commit/refresh outcome requires review."
                )
            if isinstance(exc, HTTPException):
                raise
            logging_utility.error("File upload failed: %s", type(exc).__name__)
            raise HTTPException(
                status_code=500, detail="Failed to upload file."
            ) from exc
        finally:
            if write_backend is not None and write_backend is not getattr(
                self, "storage_backend", None
            ):
                try:
                    write_backend.close()
                except Exception:
                    logging_utility.warning("Failed to close storage backend.")
            try:
                file.file.close()
            except Exception:
                logging_utility.warning("Failed to close upload stream.")

    def _require_room(self, user_id: str, size: int) -> None:
        """Refuse what would take the owner past a limit (specs/008-knowledge, FR-017).

        Uploads that run at the same moment can pass it by their own number.
        """
        if size > _limit("FILE_MAX_UPLOAD_BYTES", DEFAULT_MAX_UPLOAD_BYTES):
            raise HTTPException(status_code=413, detail="The file is too large.")
        # Every record counts until it is gone: its bytes are still stored.
        files, held = (
            self.db.query(func.count(File.id), func.coalesce(func.sum(File.bytes), 0))
            .filter(File.user_id == user_id)
            .one()
        )
        if files >= _limit(
            "FILE_MAX_COUNT_PER_OWNER", DEFAULT_MAX_OWNER_FILES
        ) or held + size > _limit("FILE_MAX_BYTES_PER_OWNER", DEFAULT_MAX_OWNER_BYTES):
            raise HTTPException(
                status_code=409, detail="Storage limit reached: delete files first."
            )

    # ──────────────────────────────────────────────────────────────────
    # Delete  — ownership enforced
    # ──────────────────────────────────────────────────────────────────

    def delete_file_by_id(self, file_id: str, *, user_id: str) -> bool:
        """
        Delete a file by ID.
        Returns False (→ 404 at router) if the file does not exist or is not
        the caller's: another tenant's file answers like a missing one.
        """
        try:
            file_record = self._owned_by(
                self.db.query(File).filter(File.id == file_id).first(), user_id
            )
            if not file_record:
                logging_utility.warning(
                    f"File with ID {file_id} not found in database for this user"
                )
                return False

            storage_locations = (
                self.db.query(FileStorage).filter(FileStorage.file_id == file_id).all()
            )
            for storage_location in storage_locations:
                try:
                    legacy_client = getattr(self, "samba_client", None)
                    if (
                        storage_location.storage_system == "samba"
                        and legacy_client is not None
                    ):
                        legacy_client.delete_file(storage_location.storage_path)
                    else:
                        backend = self._backend_for(storage_location.storage_system)
                        try:
                            backend.delete(
                                storage_location.storage_path, missing_ok=True
                            )
                        finally:
                            if backend is not getattr(self, "storage_backend", None):
                                backend.close()
                except Exception as e:
                    logging_utility.error(
                        f"Failed to delete file from storage ({storage_location.storage_system}): {type(e).__name__}"
                    )
            self.db.delete(file_record)
            self.db.commit()
            return True
        except HTTPException:
            raise
        except Exception as e:
            self.db.rollback()
            logging_utility.error(f"Error deleting file with ID {file_id}: {str(e)}")
            raise HTTPException(status_code=500, detail="Failed to delete file.") from e

    # ──────────────────────────────────────────────────────────────────
    # Soft-delete  — ownership enforced, physical bytes preserved
    # ──────────────────────────────────────────────────────────────────
    def soft_delete_file_by_id(self, file_id: str, *, user_id: str) -> bool:
        """
        Soft-delete a file by stamping deleted_at with the current UTC epoch.
        The DB row and Samba bytes are preserved; the file becomes invisible
        to all normal queries.

        Returns False (→ 404 at router) if the file does not exist, is
        already soft-deleted, or is not the caller's.
        """
        try:
            file_record = self._owned_by(self._live_file(file_id), user_id)
            if not file_record:
                logging_utility.warning(
                    "File %s not found or already deleted — soft-delete aborted.",
                    file_id,
                )
                return False

            file_record.deleted_at = int(datetime.utcnow().timestamp())
            self.db.commit()
            logging_utility.info("File %s soft-deleted by user %s.", file_id, user_id)
            return True

        except HTTPException:
            raise
        except Exception as e:
            self.db.rollback()
            logging_utility.error("Error soft-deleting file %s: %s", file_id, str(e))
            raise HTTPException(
                status_code=500, detail="Failed to soft-delete file."
            ) from e

    # ──────────────────────────────────────────────────────────────────
    # Retrieve metadata  — ownership enforced
    # ──────────────────────────────────────────────────────────────────

    def get_file_by_id(self, file_id: str, *, user_id: str) -> dict:
        """
        Retrieve file metadata by ID.
        Returns None (→ 404 at router) if the file does not exist, was soft-deleted,
        or is not the caller's.
        """
        try:
            file_record = self._owned_by(self._live_file(file_id), user_id)
            if not file_record:
                return None

            return {
                "id": file_record.id,
                "object": "file",
                "bytes": file_record.bytes,
                "created_at": int(file_record.created_at.timestamp()),
                "filename": file_record.filename,
                "purpose": file_record.purpose,
            }
        except HTTPException:
            raise
        except Exception as e:
            logging_utility.error(f"Error retrieving file with ID {file_id}: {str(e)}")
            raise HTTPException(
                status_code=500, detail="Failed to retrieve file."
            ) from e

    # ──────────────────────────────────────────────────────────────────
    # Content retrieval  — ownership enforced on all paths
    # ──────────────────────────────────────────────────────────────────

    def get_file_as_object(self, file_id: str, *, user_id: str) -> io.BytesIO:
        """
        Retrieve file content as a file-like object.
        Raises 404 if the file does not exist, was soft-deleted, or is not the caller's.
        """
        file_record = self._owned_by(self._live_file(file_id), user_id)
        if not file_record:
            raise HTTPException(status_code=404, detail="File not found")

        file_storage = (
            self.db.query(FileStorage).filter(FileStorage.file_id == file_id).first()
        )
        if not file_storage:
            raise HTTPException(status_code=404, detail="File storage record not found")
        try:
            backend = self._backend_for(getattr(file_storage, "storage_system", None))
            try:
                file_bytes = backend.get_bytes(file_storage.storage_path)
            finally:
                if backend is not getattr(self, "storage_backend", None):
                    backend.close()
            return io.BytesIO(file_bytes)
        except Exception as e:
            logging_utility.error(
                f"Error retrieving file object for ID {file_id}: {str(e)}"
            )
            raise HTTPException(
                status_code=500, detail="Failed to retrieve file."
            ) from e

    def get_file_as_base64(
        self, file_id: str, *, user_id: str, max_bytes: Optional[int] = None
    ) -> str:
        """
        Retrieve the file content as a BASE64-encoded string.
        Raises 404 if the file does not exist, was soft-deleted, or is not the caller's.
        """
        file_record = self._owned_by(self._live_file(file_id), user_id)
        if not file_record:
            raise HTTPException(status_code=404, detail="File not found")

        if max_bytes is not None:
            if type(max_bytes) is not int or max_bytes <= 0:
                raise ValueError("Invalid storage read limit")
            expected_bytes = file_record.bytes
            if type(expected_bytes) is not int or not 0 < expected_bytes <= max_bytes:
                raise HTTPException(
                    status_code=422, detail="Image exceeds storage limit or is empty."
                )

        file_storage = (
            self.db.query(FileStorage).filter(FileStorage.file_id == file_id).first()
        )
        if not file_storage:
            raise HTTPException(status_code=404, detail="File storage record not found")
        try:
            backend = self._backend_for(getattr(file_storage, "storage_system", None))
            try:
                if max_bytes is None:
                    file_bytes = backend.get_bytes(file_storage.storage_path)
                else:
                    file_bytes = backend.get_bytes_bounded(
                        file_storage.storage_path, max_bytes=expected_bytes
                    )
                    if len(file_bytes) != expected_bytes:
                        raise HTTPException(
                            status_code=422, detail="Image storage size mismatch."
                        )
            finally:
                if backend is not getattr(self, "storage_backend", None):
                    backend.close()
            return base64.b64encode(file_bytes).decode("utf-8")
        except HTTPException:
            raise
        except Exception as e:
            if max_bytes is not None:
                logging_utility.error(
                    "Bounded image retrieval failed: %s", type(e).__name__
                )
                raise HTTPException(
                    status_code=422, detail="Image attachment unavailable or invalid."
                ) from None
            logging_utility.error(
                f"Error retrieving BASE64 for file ID {file_id}: {str(e)}"
            )
            raise HTTPException(
                status_code=500, detail="Failed to retrieve file."
            ) from e

    def get_file_as_base64_internal(self, file_id: str) -> Optional[str]:
        """
        Trusted internal retrieval — NO ownership check.
        Called by NativeExecutionService on behalf of the orchestrator,
        where the caller has already been authenticated upstream.
        Returns None instead of raising so callers can silently skip
        missing, soft-deleted or expired attachments.
        """
        try:
            file_record = self._live_file(file_id)
            if not file_record:
                logging_utility.warning(
                    "get_file_as_base64_internal: file_id=%s not found.", file_id
                )
                return None

            file_storage = (
                self.db.query(FileStorage)
                .filter(FileStorage.file_id == file_id)
                .first()
            )
            if not file_storage:
                logging_utility.warning(
                    "get_file_as_base64_internal: no storage record for file_id=%s.",
                    file_id,
                )
                return None

            backend = self._backend_for(getattr(file_storage, "storage_system", None))
            try:
                file_bytes = backend.get_bytes(file_storage.storage_path)
            finally:
                if backend is not getattr(self, "storage_backend", None):
                    backend.close()
            return base64.b64encode(file_bytes).decode("utf-8")

        except Exception as e:
            logging_utility.warning(
                "get_file_as_base64_internal: failed for file_id=%s — %s",
                file_id,
                str(e),
            )
            return None

    def get_file_with_metadata(
        self, file_id: str, *, user_id: str
    ) -> Tuple[Iterator[bytes], str, str]:
        """
        Returns (chunks, filename, mime_type) for download use: the object is read as it is
        sent, never whole.
        Raises 404 if the file does not exist, was soft-deleted, or is not the caller's:
        there is no way to skip the ownership check.

        NOTE: the signed-URL download endpoint is intentionally unauthenticated.
        Core passes the file's own owner as ``user_id`` there, because the link's
        signature has already proved the request legitimate.
        """
        file_record = self._owned_by(self._live_file(file_id), user_id)
        if not file_record:
            raise HTTPException(status_code=404, detail="File not found")
        file_storage = (
            self.db.query(FileStorage).filter(FileStorage.file_id == file_id).first()
        )
        if not file_storage:
            raise HTTPException(status_code=404, detail="File storage record not found")
        backend = None
        try:
            backend = self._backend_for(getattr(file_storage, "storage_system", None))
            chunks = backend.open_stream(file_storage.storage_path)
        except Exception as e:
            if backend is not None:
                self._release(backend)
            logging_utility.error(
                "Error streaming file ID %s: %s", file_id, type(e).__name__
            )
            raise HTTPException(
                status_code=500, detail="Failed to retrieve file."
            ) from e

        def stream() -> Iterator[bytes]:
            try:
                yield from chunks
            finally:
                self._release(backend)

        filename = file_record.filename or f"{file_id}"
        mime_type = file_record.mime_type or "application/octet-stream"
        return (stream(), filename, mime_type)

    def _release(self, backend: StorageBackend) -> None:
        if backend is not getattr(self, "storage_backend", None):
            backend.close()

    def get_file_as_signed_url(
        self,
        file_id: str,
        *,
        user_id: str,
        expires_in: int = 3600,
        label: str = None,
        use_real_filename: bool = False,
    ) -> str:
        """
        Generate a signed Markdown-safe URL in the format Core's download route verifies:
        HMAC-SHA256 over ``{file_id}:{expires}:{use_real_filename}`` under SIGNED_URL_SECRET,
        served from DOWNLOAD_BASE_URL.

        Raises 422 if expires_in is not between 1 and MAX_SIGNED_URL_LIFETIME_SECONDS.
        Raises 404 if the file does not exist, was soft-deleted, or is not the caller's.
        Raises 500 if SIGNED_URL_SECRET or DOWNLOAD_BASE_URL is not configured: there is
        no fallback secret, so a link is never signed with a key anyone can guess.
        """
        if not 1 <= expires_in <= MAX_SIGNED_URL_LIFETIME_SECONDS:
            raise HTTPException(
                status_code=422,
                detail=(
                    "expires_in must be between 1 and "
                    f"{MAX_SIGNED_URL_LIFETIME_SECONDS} seconds"
                ),
            )

        file_record = self._owned_by(self._live_file(file_id), user_id)
        if not file_record:
            raise HTTPException(
                status_code=404, detail=f"File with ID {file_id} not found"
            )

        secret_key = os.getenv("SIGNED_URL_SECRET", "")
        base_url = os.getenv("DOWNLOAD_BASE_URL", "").rstrip("/")
        if not secret_key or not base_url:
            raise HTTPException(
                status_code=500,
                detail="SIGNED_URL_SECRET or DOWNLOAD_BASE_URL not configured",
            )

        expiration_timestamp = int(datetime.utcnow().timestamp() + expires_in)
        data = f"{file_id}:{expiration_timestamp}:{str(use_real_filename).lower()}"
        signature = hmac.new(
            key=secret_key.encode(), msg=data.encode(), digestmod=hashlib.sha256
        ).hexdigest()
        query = urlencode(
            {
                "file_id": file_id,
                "expires": expiration_timestamp,
                "signature": signature,
                "use_real_filename": use_real_filename,
            }
        )
        signed_url = (
            f"{base_url}?{query}"
            if base_url.endswith(_DOWNLOAD_PATH)
            else f"{base_url}{_DOWNLOAD_PATH}?{query}"
        )

        if label:
            return f"[{label}](<{signed_url}>)"
        return f"<{signed_url}>"
