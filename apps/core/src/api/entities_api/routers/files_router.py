import hashlib
import hmac
import logging
import os
from datetime import datetime
from typing import Annotated, List, Optional
from urllib.parse import quote, urlencode

from dotenv import load_dotenv
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse
from projectdavid_common.validation import FileDeleteResponse, FileResponse
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.dependencies import (
    get_api_key,
    get_db,
    get_sandbox_caller,
    is_sandbox_or_admin,
)
from src.api.entities_api.models.models import ApiKey as ApiKeyModel
from src.api.entities_api.models.models import File as FileModel
from src.api.entities_api.models.models import User
from src.api.entities_api.services.erasure_state import erasure_state
from src.api.entities_api.services.file_service import FileService
from src.api.entities_api.services.generated_artifact_registration import (
    decode_artifact_upload_token,
    register_execution_artifact,
)
from src.api.entities_api.services.ingestion.source_deletion import (
    delete_source,
    remove_storage_replicas,
    soft_delete_source,
)
from src.api.entities_api.services.request_activity import track_authenticated_request
from src.api.entities_api.services.storable_values import refuse_unstorable

load_dotenv()
router = APIRouter()
logger = logging.getLogger(__name__)

# The longest lifetime a signed download link may be given: one day. A link is a bearer
# credential, so a leaked one must not stay valid for years (PI-10). The services package
# signs with the same bound (projectdavid_services.services.file_service).
MAX_SIGNED_URL_LIFETIME_SECONDS = 86_400

# A download runs nothing on this origin (INV-KNW-08): a link shows in the browser only a type of
# this list, and every other file, of HTML, SVG and script too, is saved. What is shown is shown
# without any right of the origin, except a PDF, which the browser's own viewer reads.
SHOWN_TYPES = frozenset(
    {
        "application/pdf",
        "image/gif",
        "image/jpeg",
        "image/png",
        "image/webp",
        "text/plain",
    }
)
SHOWN_POLICY = "default-src 'none'; sandbox"


#: The largest file that is sent as base64 where the operator sets nothing else. A client of an
#: earlier release reads documents of up to this size this way to index them.
DEFAULT_MAX_BASE64_BYTES = 100 * 1024 * 1024


def _max_base64_bytes() -> int:
    value = os.getenv("FILE_BASE64_MAX_BYTES", "").strip()
    return (
        int(value) if value.isdigit() and int(value) > 0 else DEFAULT_MAX_BASE64_BYTES
    )


def _content_disposition(kind: str, name: str) -> str:
    """``Content-Disposition`` for a name in any script: a header of ASCII, with the real name
    encoded beside a plain one where the two differ (RFC 5987)."""
    plain = "".join(c if " " <= c <= "~" and c not in '"\\' else "_" for c in name)
    value = f'{kind}; filename="{plain}"'
    if plain != name:
        value += f"; filename*=UTF-8''{quote(name, safe='')}"
    return value


# ----------------------------------------------------------------------
# Signed URL download
# ----------------------------------------------------------------------


@router.get(
    "/files/download",
    include_in_schema=False,
    response_class=StreamingResponse,
    summary="Download file via signed URL (no API key required)",
)
def download_file(
    file_id: str = Query(...),
    expires: int = Query(...),
    signature: str = Query(...),
    use_real_filename: bool = Query(False),
    as_attachment: Annotated[Optional[List[str]], Query()] = None,
    db: Session = Depends(get_db, scope="function"),
):
    if datetime.utcnow().timestamp() > expires:
        logger.warning(f"Download URL expired for file_id: {file_id}")
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Signed URL expired")

    save = _asked_to_save(as_attachment)
    if not _verify_sig(file_id, expires, signature, use_real_filename, save):
        logger.warning(f"Invalid signature for file_id: {file_id}")
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid signature")

    logger.info(f"Signature OK, proceeding to stream file_id: {file_id}")

    # A link minted before a soft deletion must stop working with it (INV-KNW-02).
    file_record = (
        db.query(FileModel)
        .filter(FileModel.id == file_id, FileModel.deleted_at.is_(None))
        .first()
    )

    if not file_record or not file_record.user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")

    # A signed URL is a bearer credential, even though it bypasses API-key
    # authentication. Register its owner before the fresh receipt read, so
    # admitted streams remain visible to the account-erasure coordinator.
    owner_id = file_record.user_id
    track_authenticated_request(owner_id)
    with SessionLocal() as admission_db:
        if erasure_state(admission_db, owner_id) is not None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")

    svc = FileService(db)
    stream, orig_name, mime = svc.get_file_with_metadata(
        file_id,
        user_id=owner_id,
    )

    fname = orig_name if use_real_filename else file_id
    media_type = mime or "application/octet-stream"
    declared = media_type.split(";", 1)[0].strip().lower()
    disp = "inline" if declared in SHOWN_TYPES and not save else "attachment"
    headers = {
        "Content-Disposition": _content_disposition(disp, fname),
        "X-Content-Type-Options": "nosniff",
    }
    if disp == "inline" and declared != "application/pdf":
        headers["Content-Security-Policy"] = SHOWN_POLICY

    return StreamingResponse(stream, media_type=media_type, headers=headers)


# ----------------------------------------------------------------------
# Upload
# ----------------------------------------------------------------------


@router.post(
    "/uploads",
    response_model=FileResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a file",
)
def upload_file_endpoint(
    purpose: str = Form(..., description="Purpose (e.g. assistants)"),
    file: UploadFile = File(...),
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
) -> FileResponse:
    user_id = auth_key.user_id

    logger.info(
        "User %s uploading %s (%s)",
        user_id,
        file.filename,
        purpose,
    )
    refuse_unstorable(FileModel, {"purpose": purpose})

    service = FileService(db)

    created = service.upload_file(
        file=file,
        request=type(
            "Req",
            (),
            {
                "purpose": purpose,
                "user_id": user_id,
            },
        ),
    )

    return FileResponse.model_validate(created)


@router.post("/internal/sandbox/artifacts", status_code=201, include_in_schema=False)
def upload_sandbox_artifact(
    owner_id: str = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_sandbox_caller),
):
    """Trusted sandbox service delegates ownership, not the socket client."""
    if not is_sandbox_or_admin(db, auth_key):
        raise HTTPException(403, "Admin privileges required.")
    track_authenticated_request(owner_id)
    with SessionLocal() as admission_db:
        if (
            erasure_state(admission_db, owner_id) is not None
            or admission_db.get(User, owner_id) is None
        ):
            raise HTTPException(403, "Sandbox access denied.")
    # Fail before persistence if download signing is misconfigured.
    if not os.getenv("SIGNED_URL_SECRET") or not os.getenv("DOWNLOAD_BASE_URL"):
        raise HTTPException(503, "Download signing unavailable.")
    created = FileService(db).upload_file(
        file=file,
        request=type("Req", (), {"purpose": "assistants", "user_id": owner_id}),
    )
    result = FileResponse.model_validate(created)
    return {
        "id": result.id,
        "filename": result.filename,
        "url": _build_signed_url(result.id, 600, True),
    }


@router.post(
    "/internal/sandbox/execution-artifacts", status_code=201, include_in_schema=False
)
def upload_execution_artifact(
    upload_token: str = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_sandbox_caller),
):
    """Register a generated file using only Core-issued execution provenance."""
    if not is_sandbox_or_admin(db, auth_key):
        raise HTTPException(403, "Admin privileges required.")
    execution = decode_artifact_upload_token(upload_token)
    track_authenticated_request(execution.owner_id)
    with SessionLocal() as admission_db:
        if (
            erasure_state(admission_db, execution.owner_id) is not None
            or admission_db.get(User, execution.owner_id) is None
        ):
            raise HTTPException(403, "Sandbox access denied.")
    if not os.getenv("SIGNED_URL_SECRET") or not os.getenv("DOWNLOAD_BASE_URL"):
        raise HTTPException(503, "Download signing unavailable.")
    created = register_execution_artifact(db, FileService(db), execution, file)
    result = FileResponse.model_validate(created)
    return {
        "id": result.id,
        "filename": result.filename,
        "mime_type": created.mime_type,
        "url": _build_signed_url(result.id, 600, True),
    }


# ----------------------------------------------------------------------
# List files — NEW
#
# Authenticated, owner-scoped, soft-deleted files excluded.
#
# Ordering: created_at DESC, id DESC
# Cursor: file ID from the previous page.
# ----------------------------------------------------------------------


@router.get(
    "/files",
    response_model=dict,
    summary="List files belonging to the authenticated user",
)
def list_files_endpoint(
    limit: int = Query(50, ge=1, le=100),
    after: str | None = Query(
        None,
        description="Last file ID from the previous page",
    ),
    purpose: str | None = Query(None),
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    scope = (
        FileModel.user_id == auth_key.user_id,
        FileModel.deleted_at.is_(None),
    )

    query = db.query(FileModel).filter(*scope)

    if purpose is not None:
        query = query.filter(FileModel.purpose == purpose)

    if after:
        anchor = (
            db.query(FileModel)
            .filter(
                FileModel.id == after,
                *scope,
            )
            .first()
        )

        if anchor is None or (purpose is not None and anchor.purpose != purpose):
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                "File cursor not found",
            )

        query = query.filter(
            or_(
                FileModel.created_at < anchor.created_at,
                and_(
                    FileModel.created_at == anchor.created_at,
                    FileModel.id < anchor.id,
                ),
            )
        )

    records = (
        query.order_by(
            FileModel.created_at.desc(),
            FileModel.id.desc(),
        )
        .limit(limit + 1)
        .all()
    )

    has_more = len(records) > limit
    page = records[:limit]

    return {
        "object": "list",
        "data": [
            FileResponse.model_validate(file).model_dump(mode="json") for file in page
        ],
        "first_id": page[0].id if page else None,
        "last_id": page[-1].id if page else None,
        "has_more": has_more,
    }


# ----------------------------------------------------------------------
# Retrieve metadata
# ----------------------------------------------------------------------


@router.get(
    "/files/{file_id}",
    response_model=FileResponse,
    summary="Retrieve file metadata",
)
def retrieve_file_metadata(
    file_id: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    user_id = auth_key.user_id

    logger.info(
        "User %s reading metadata for %s",
        user_id,
        file_id,
    )

    data = FileService(db).get_file_by_id(
        file_id,
        user_id=user_id,
    )

    if not data:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "File not found",
        )

    return FileResponse.model_validate(data)


# ----------------------------------------------------------------------
# Hard delete
# ----------------------------------------------------------------------


@router.delete(
    "/files/{file_id}",
    response_model=FileDeleteResponse,
    summary="Hard-delete a file (removes DB row and durable storage bytes)",
)
def delete_file_endpoint(
    file_id: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    user_id = auth_key.user_id

    logger.info(
        "User %s hard-deleting %s",
        user_id,
        file_id,
    )

    try:
        removed = delete_source(
            db,
            user_id,
            file_id,
            eligible=lambda source, replicas: True,
            remove_replica_rows=remove_storage_replicas,
        )
        if not removed:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.error(
            "Source deletion incomplete for %s: %s", file_id, type(exc).__name__
        )
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "File deletion could not be confirmed. Retry the request.",
        ) from exc

    return FileDeleteResponse(
        id=file_id,
        object="file",
        deleted=True,
    )


# ----------------------------------------------------------------------
# Soft delete
# ----------------------------------------------------------------------


@router.patch(
    "/files/{file_id}/soft-delete",
    response_model=FileDeleteResponse,
    summary="Soft-delete a file (preserves durable bytes, hides from normal queries)",
)
def soft_delete_file_endpoint(
    file_id: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    user_id = auth_key.user_id

    logger.info(
        "User %s soft-deleting %s",
        user_id,
        file_id,
    )

    try:
        if not soft_delete_source(db, user_id, file_id):
            raise HTTPException(
                status.HTTP_404_NOT_FOUND, "File not found or already deleted"
            )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return FileDeleteResponse(
        id=file_id,
        object="file",
        deleted=True,
    )


# ----------------------------------------------------------------------
# Signed URL generation
# ----------------------------------------------------------------------


@router.get(
    "/files/{file_id}/signed-url",
    response_model=dict,
    summary="Generate a temporary signed download URL",
)
def generate_signed_url(
    file_id: str,
    expires_in: int = Query(
        600,
        description=(
            "Seconds until link expires, from 1 to "
            f"{MAX_SIGNED_URL_LIFETIME_SECONDS} (one day)"
        ),
    ),
    use_real_filename: bool = Query(False),
    as_attachment: Annotated[
        bool, Query(description="The link saves the file, whatever its type")
    ] = False,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    user_id = auth_key.user_id

    # No link outlives MAX_SIGNED_URL_LIFETIME_SECONDS, however the handler is reached.
    if not 1 <= expires_in <= MAX_SIGNED_URL_LIFETIME_SECONDS:
        raise HTTPException(
            422,
            f"expires_in must be between 1 and {MAX_SIGNED_URL_LIFETIME_SECONDS} seconds",
        )

    file_record = (
        db.query(FileModel)
        .filter(
            FileModel.id == file_id,
            FileModel.deleted_at.is_(None),
        )
        .first()
    )

    # Another tenant's file answers exactly like a missing one, so minting a
    # link never confirms that the file exists (INV-IAM-08).
    if not file_record or file_record.user_id != user_id:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "File not found",
        )

    url = _build_signed_url(file_id, expires_in, use_real_filename, as_attachment)
    logger.info("User %s generated signed URL for %s", user_id, file_id)
    return {"signed_url": url}


def _build_signed_url(
    file_id: str, expires_in: int, use_real_filename: bool, as_attachment: bool = False
) -> str:
    secret = os.getenv("SIGNED_URL_SECRET", "")
    base_url = os.getenv("DOWNLOAD_BASE_URL", "").rstrip("/")

    if not secret or not base_url:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "SIGNED_URL_SECRET or DOWNLOAD_BASE_URL not configured",
        )

    exp = int(datetime.utcnow().timestamp() + expires_in)
    payload = _signed_payload(file_id, exp, use_real_filename, as_attachment)

    sig = hmac.new(
        secret.encode(),
        payload.encode(),
        hashlib.sha256,
    ).hexdigest()

    fields = {
        "file_id": file_id,
        "expires": exp,
        "signature": sig,
        "use_real_filename": use_real_filename,
    }
    if as_attachment:
        fields["as_attachment"] = "true"
    query = urlencode(fields)

    target_path = "/v1/files/download"

    url = (
        f"{base_url}?{query}"
        if base_url.endswith(target_path)
        else f"{base_url}{target_path}?{query}"
    )

    return url


# ----------------------------------------------------------------------
# Base64 content
# ----------------------------------------------------------------------


@router.get(
    "/files/{file_id}/base64",
    response_model=dict,
    summary="Get file as Base64",
)
def get_file_as_base64(
    file_id: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    user_id = auth_key.user_id

    logger.info(
        "User %s requesting base64 for %s",
        user_id,
        file_id,
    )

    service = FileService(db)
    # The whole object, and a third more as text, is held to answer this: a larger one is
    # fetched by a download link, which streams it.
    record = service.get_file_by_id(file_id, user_id=user_id)
    if record and record["bytes"] > _max_base64_bytes():
        raise HTTPException(
            413, "The file is too large to send as base64: use a download link."
        )
    b64 = service.get_file_as_base64(
        file_id,
        user_id=user_id,
    )

    return {
        "file_id": file_id,
        "base64": b64,
    }


# ----------------------------------------------------------------------
# Signature verification
# ----------------------------------------------------------------------


def _signed_payload(file_id: str, exp: int, real_name: bool, save: bool) -> str:
    """What a link's signature covers. A link that saves says so here, so that nobody can add the
    choice or take it away; without it the payload is what earlier links were signed over.
    """
    payload = f"{file_id}:{exp}:{str(real_name).lower()}"
    return f"{payload}:attachment" if save else payload


def _asked_to_save(as_attachment: Optional[List[str]]) -> bool:
    """A link's ``as_attachment``: left out, or given once as ``true`` or ``false``."""
    if as_attachment is None:
        return False
    if len(as_attachment) != 1 or as_attachment[0] not in ("true", "false"):
        raise HTTPException(422, "as_attachment must be true or false, given once")
    return as_attachment[0] == "true"


def _verify_sig(
    file_id: str,
    exp: int,
    sig: str,
    real_name: bool,
    save: bool = False,
) -> bool:
    secret = os.getenv("SIGNED_URL_SECRET", "")

    if not secret:
        logger.critical("SIGNED_URL_SECRET is not configured!")
        return False

    payload = _signed_payload(file_id, exp, real_name, save)

    expected = hmac.new(
        secret.encode(),
        payload.encode(),
        hashlib.sha256,
    ).hexdigest()

    return hmac.compare_digest(expected, sig)
