import hashlib
import json
import logging
import os
import struct
import uuid
from functools import lru_cache
from typing import Annotated, List

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi import Path as FastApiPath
from fastapi import Query, status
from projectdavid_common import ValidationInterface
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.api.entities_api.clients.vector_storage_bridge import (
    StorageBridgeUnavailable,
    StorageCreditUnavailable,
)
from src.api.entities_api.dependencies import get_api_key, get_db
from src.api.entities_api.models.models import ApiKey as ApiKeyModel
from src.api.entities_api.models.models import VectorStore, VectorStoreFile
from src.api.entities_api.services import deletion_journal
from src.api.entities_api.services.erasure_state import require_mutable_user
from src.api.entities_api.services.ingestion.association_reconciliation import (
    detach_association,
    lock_active_store,
)
from src.api.entities_api.services.ingestion.inventory import (
    detach_raw_inventory,
    raw_receipt,
    raw_request_identity,
    record_raw,
    record_raw_batch,
    save_raw_receipt,
)
from src.api.entities_api.services.ingestion.lifecycle import (
    IngestionConflict,
    Status,
    StoreStatus,
)
from src.api.entities_api.services.ingestion.native_api import (
    AttachmentRead,
    NativeAttachmentCreate,
    RawAttachmentCreate,
    StoreCreate,
    StoreRead,
    admit_attachment,
    read_attachments,
    validate_embedding_model,
)
from src.api.entities_api.services.ingestion.storage_entitlement import (
    require_metered,
    require_read,
)
from src.api.entities_api.services.ingestion.store_deletion import (
    begin_store_deletion,
    finish_store_deletion,
    new_collection_name,
    validate_store_config,
)
from src.api.entities_api.services.ingestion.text_search import (
    TextSearch,
    query_text_store,
)
from src.api.entities_api.services.ingestion.visibility import query_visible_store
from src.api.entities_api.services.vector_runtime.base_vector_store import (
    StoreExistsError,
)
from src.api.entities_api.services.vector_runtime.schemas import (
    VectorHit,
    VectorSearch,
    VectorUpsert,
    VectorUpsertResult,
)
from src.api.entities_api.services.vector_runtime.vector_store_manager import (
    VectorStoreManager,
)
from src.api.entities_api.services.vectors_service import (
    DatabaseConflictError,
    VectorStoreDBError,
    VectorStoreDBService,
    VectorStoreFileNotFoundError,
)
from src.api.entities_api.utilities.check_admin_status import _is_admin

router = APIRouter()
logger = logging.getLogger(__name__)


RECORD_EXISTS = "A file with this id is already recorded in the store."


def max_stores_per_owner() -> int:
    value = os.getenv("VECTOR_STORE_MAX_PER_OWNER", "").strip()
    return int(value) if value.isdigit() and int(value) > 0 else 100


@lru_cache(maxsize=1)
def get_vector_runtime():
    return VectorStoreManager()


def _storage_call(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except HTTPException:
        raise
    except StorageCreditUnavailable as exc:
        raise HTTPException(
            status_code=402, detail="Insufficient vector storage credit."
        ) from exc
    except StorageBridgeUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="Vector storage funding unavailable."
        ) from exc
    except IngestionConflict as exc:
        raise HTTPException(status_code=404, detail="Vector store not found.") from exc
    except StoreExistsError as exc:
        raise HTTPException(
            status_code=409, detail="Vector store already exists."
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail="Invalid vector configuration or dimensions."
        ) from exc
    except Exception as exc:
        logger.error("Vector storage operation failed: %s", exc)
        raise HTTPException(
            status_code=503, detail="Vector storage unavailable."
        ) from exc


def _require_store_access(
    store_id: str, auth_key: ApiKeyModel, service: VectorStoreDBService
):
    # Its owner only: an administrator manages accounts and settings, and reads or changes
    # what an owner stored with that owner's key (constitution I).
    store = service.get_vector_store_by_id(store_id)
    if not store or store.user_id != auth_key.user_id:
        raise HTTPException(status_code=404, detail="Vector store not found.")
    if store.status == ValidationInterface.StatusEnum.deleted:
        raise HTTPException(status_code=404, detail="Vector store not found.")
    return store


def _lock_store_for_write(db, store, store_id):
    locked = _storage_call(lock_active_store, db, store.user_id, store_id)
    if locked.collection_name != store.collection_name:
        raise HTTPException(status_code=404, detail="Vector store not found.")
    return locked


def _store_id(owner_id: str, named: str) -> str:
    """The id of a new store is the server's, made of its owner and the name that the caller sent.

    Two owners who send the same name get two stores, so no answer says that another tenant
    has it (GAP-188); the owner who sends it again, a retried create, is told that it exists.
    """
    return "vect_" + hashlib.sha256(f"{owner_id}\0{named}".encode()).hexdigest()[:32]


def _record_id(store_id: str, named: str) -> str:
    """The same for the record of a raw file, within its store."""
    return "vsf_" + hashlib.sha256(f"{store_id}\0{named}".encode()).hexdigest()[:32]


def _named_record(db: Session, store_id: str, named: str) -> str:
    """The record that a path means: that id, else the raw file that the caller named so."""
    literal = select(VectorStoreFile.id).where(
        VectorStoreFile.id == named, VectorStoreFile.vector_store_id == store_id
    )
    if db.execute(literal).first() is not None:
        return named
    return _record_id(store_id, named)


def _refuse_a_kept_record(db: Session, store_id: str, named: str) -> None:
    """409 where the store has that record already. The caller holds the store's lock."""
    kept = select(VectorStoreFile.id).where(
        VectorStoreFile.vector_store_id == store_id,
        VectorStoreFile.id.in_((named, _record_id(store_id, named))),
    )
    if db.execute(kept.with_for_update()).first() is not None:
        raise HTTPException(status_code=409, detail=RECORD_EXISTS)


# ── Vector Store CRUD ─────────────────────────────────────────────────────────


@router.post(
    "/vector-stores",
    response_model=StoreRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create Vector Store",
    description=(
        "Creates a new vector-store.\n\n"
        "- **Regular callers** → the store is assigned to *their* user-id.\n"
        "- **Admins** → may pass the optional `owner_id` query-param to create "
        "the store for a different user."
    ),
)
def create_vector_store(
    data: StoreCreate,
    owner_id: str | None = Query(
        default=None,
        description="Target user-id (admin-only). If omitted, the store is created for the caller.",
    ),
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    if owner_id is None:
        owner_id = auth_key.user_id
    elif owner_id != auth_key.user_id and not _is_admin(auth_key.user_id, db):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only admins may specify owner_id.",
        )

    logger.info(
        "Create vector-store  owner=%s  requested_by=%s",
        owner_id,
        auth_key.user_id,
    )
    require_mutable_user(db, owner_id)
    _storage_call(validate_store_config, data.config)
    embedding_model = getattr(data, "embedding_model", None)
    _storage_call(
        validate_embedding_model,
        embedding_model,
        data.vector_size,
        data.distance_metric,
    )
    service = VectorStoreDBService(db)
    store_id = _store_id(owner_id, data.shared_id)
    # A store that was made under the name itself counts for its own owner only.
    kept = service.get_vector_store_by_id(data.shared_id)
    if (kept is not None and kept.user_id == owner_id) or (
        service.get_vector_store_by_id(store_id) is not None
    ):
        raise HTTPException(status_code=409, detail="Vector store already exists.")
    # Each store is a collection of the vector database (specs/008-knowledge, FR-017).
    if service.count_stores(owner_id) >= max_stores_per_owner():
        raise HTTPException(
            status_code=409,
            detail="Vector store limit reached: delete a vector store first.",
        )
    runtime = get_vector_runtime()
    collection_name = new_collection_name()
    logger.info("Allocating collection %s for store %s", collection_name, store_id)
    _storage_call(
        runtime.create_store,
        store_name=collection_name,
        vector_size=data.vector_size,
        distance=data.distance_metric,
    )
    try:
        return service.create_vector_store(
            shared_id=store_id,
            name=data.name,
            user_id=owner_id,
            vector_size=data.vector_size,
            distance_metric=data.distance_metric,
            config=data.config,
            collection_name=collection_name,
            embedding_model=embedding_model,
        )
    except Exception as exc:
        # Only a definite uniqueness conflict proves that our new physical
        # collection cannot be referenced by a committed store. An ambiguous
        # commit must not be compensated by deleting possibly live data.
        if isinstance(exc, DatabaseConflictError):
            try:
                runtime.delete_store(collection_name)
            except Exception:
                logger.exception("Failed to compensate vector collection creation")
            raise HTTPException(
                status_code=409, detail="Vector store already exists."
            ) from exc
        logger.error(
            "Collection metadata creation unconfirmed | collection=%s", collection_name
        )
        raise HTTPException(
            status_code=500, detail="Vector store metadata creation failed."
        ) from exc


@router.get(
    "/vector-stores",
    response_model=List[StoreRead],
    summary="List current user's Vector Stores",
)
def list_my_vector_stores(
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    service = VectorStoreDBService(db)
    return service.get_stores_by_user(auth_key.user_id)


@router.get(
    "/vector-stores/admin/by-user",
    response_model=List[StoreRead],
    summary="(Admin) List vector-stores for a given user",
)
def list_vector_stores_by_user(
    owner_id: str = Query(..., description="Target user-id"),
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    if not _is_admin(auth_key.user_id, db):
        raise HTTPException(status_code=403, detail="Admin privilege required.")
    service = VectorStoreDBService(db)
    return service.get_stores_by_user(owner_id)


@router.get(
    "/vector-stores/lookup/collection",
    response_model=StoreRead,
    summary="Get Vector Store by Collection Name",
    description="Retrieves vector-store metadata using its unique collection name.",
)
def get_vector_store_by_collection(
    name: str = Query(..., description="Collection name to look up"),
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    service = VectorStoreDBService(db)
    store = service.get_vector_store_by_collection_name(name)
    if not store or store.user_id != auth_key.user_id:
        raise HTTPException(status_code=404, detail="Collection not found.")
    if store.status == ValidationInterface.StatusEnum.deleted:
        raise HTTPException(status_code=404, detail="Vector store not found.")
    return store


@router.get(
    "/vector-stores/{vector_store_id}",
    response_model=StoreRead,
)
def get_vector_store(
    vector_store_id: str = FastApiPath(...),
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    service = VectorStoreDBService(db)
    store = service.get_vector_store_by_id(vector_store_id)
    if not store or store.user_id != auth_key.user_id:
        raise HTTPException(status_code=404, detail="Vector store not found.")
    if store.status == ValidationInterface.StatusEnum.deleted:
        raise HTTPException(status_code=404, detail="Vector store not found.")
    return store


@router.delete(
    "/vector-stores/{vector_store_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete Vector Store",
    description=(
        "Deletes a vector store.\n\n"
        "- **Soft-delete** (default, `permanent=false`) → stamps `deleted_at` and sets "
        "`status=deleted`. The store becomes invisible to all normal read/write paths "
        "immediately. No route restores it: its record and Qdrant collection are destroyed "
        "after a grace period (48 hours by default).\n\n"
        "- **Hard-delete** (`permanent=true`) → permanently destroys the DB record and the "
        "backing Qdrant collection. Irreversible deletion intent is committed before "
        "collection cleanup; failed cleanup is retried against the hidden store."
    ),
)
def delete_vector_store(
    vector_store_id: str = FastApiPath(...),
    permanent: bool = Query(
        False,
        description="Set true to permanently destroy the DB record and Qdrant collection.",
    ),
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    logger.info(
        "User '%s' – delete store %s permanent=%s",
        auth_key.user_id,
        vector_store_id,
        permanent,
    )
    service = VectorStoreDBService(db)
    store = service.get_vector_store_by_id(vector_store_id)
    if not store or store.user_id != auth_key.user_id:
        raise HTTPException(status_code=404, detail="Vector store not found.")

    def remove_collection(name):
        result = get_vector_runtime().delete_store(name)
        return result.get("status") in {"deleted", "absent"}

    try:
        started = _storage_call(
            begin_store_deletion,
            db,
            store.user_id,
            vector_store_id,
            store.collection_name,
            permanent=permanent,
        )
        if not started:
            raise HTTPException(status_code=404, detail="Vector store not found.")
        # Irreversible intent is durable BEFORE any external delete request.
        db.commit()
        deletion_journal.stands()
        if permanent:
            _storage_call(
                finish_store_deletion,
                db,
                store.user_id,
                vector_store_id,
                store.collection_name,
                remove_collection=remove_collection,
            )
            db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.error("Vector store metadata deletion failed: %s", exc)
        raise HTTPException(
            status_code=503, detail="Vector store deletion could not be confirmed."
        ) from exc


# ── Vector Store Files ────────────────────────────────────────────────────────


@router.post(
    "/vector-stores/{vector_store_id}/files",
    response_model=AttachmentRead,
    status_code=status.HTTP_201_CREATED,
)
def add_file(
    file_data: NativeAttachmentCreate | RawAttachmentCreate,
    vector_store_id: str = FastApiPath(...),
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    service = VectorStoreDBService(db)
    store = _require_store_access(vector_store_id, auth_key, service)
    if isinstance(file_data, NativeAttachmentCreate):
        try:
            result = _storage_call(
                admit_attachment,
                db,
                store.user_id,
                vector_store_id,
                file_data.source_file_id,
                collection_name=store.collection_name,
            )
            db.commit()
            return result
        except Exception:
            db.rollback()
            raise
    locked = _lock_store_for_write(db, store, vector_store_id)
    if getattr(locked, "embedding_model", None) is not None:
        raise HTTPException(
            status_code=409, detail="Native stores require uploaded source attachments."
        )
    _refuse_a_kept_record(db, vector_store_id, file_data.file_id)
    return service.create_vector_store_file(
        vector_store_id=vector_store_id,
        file_id=_record_id(vector_store_id, file_data.file_id),
        file_name=file_data.file_name,
        file_path=file_data.file_path,
        status=file_data.status or ValidationInterface.StatusEnum.completed,
        meta_data=file_data.meta_data,
    )


@router.get(
    "/vector-stores/{vector_store_id}/files",
    response_model=List[AttachmentRead],
)
def list_files(
    vector_store_id: str = FastApiPath(...),
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    service = VectorStoreDBService(db)
    store = _require_store_access(vector_store_id, auth_key, service)
    return _storage_call(
        read_attachments,
        db,
        store.user_id,
        vector_store_id,
        collection_name=store.collection_name,
    )


@router.get(
    "/vector-stores/{vector_store_id}/files/{file_id}", response_model=AttachmentRead
)
def get_file(
    vector_store_id: str,
    file_id: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    store = _require_store_access(vector_store_id, auth_key, VectorStoreDBService(db))
    return _storage_call(
        read_attachments,
        db,
        store.user_id,
        vector_store_id,
        association_id=_named_record(db, vector_store_id, file_id),
        collection_name=store.collection_name,
    )


@router.delete(
    "/vector-stores/{vector_store_id}/files",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_file(
    vector_store_id: str = FastApiPath(...),
    file_path: str = Query(...),
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    service = VectorStoreDBService(db)
    store = _require_store_access(vector_store_id, auth_key, service)
    # Managed attachments must be detached by association ID. Metered raw
    # points become invisible when their SQL rows and events commit.
    locked_store = _lock_store_for_write(db, store, vector_store_id)
    collection = locked_store.collection_name
    try:
        raw_ids = _storage_call(
            detach_raw_inventory, db, locked_store, file_path=file_path
        )
        # An unmarked legacy point has no SQL visibility fence. Preserve its
        # existing confirmed-removal contract. This never deletes raw markers.
        try:
            runtime = _storage_call(get_vector_runtime)
            _storage_call(runtime.delete_file_from_store, collection, file_path)
        except HTTPException:
            # A remote outage must not keep confirmed metered inventory live.
            # Legacy visibility is uncertain: keep the file locators, report
            # failure to the caller, and let a later retry finish legacy work.
            if raw_ids:
                db.commit()
                deletion_journal.stands()
            raise
        try:
            service.delete_vector_store_file_by_path(
                locked_store.id, file_path, commit=False
            )
        except VectorStoreFileNotFoundError:
            pass
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except VectorStoreDBError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500, detail="File metadata deletion failed."
        ) from exc
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=503, detail="File deletion could not be confirmed."
        ) from exc

    # No remote deletion of a metered point before confirmed SQL commit.
    # Retain immutable detach events for later reclamation. A new publication
    # cannot reuse these point IDs. Never issue a delayed path-wide delete.
    if raw_ids:
        try:
            for i in range(0, len(raw_ids), 256):
                runtime.delete_points(collection, raw_ids[i : i + 256])
        except Exception:
            logger.warning(
                "Raw vector physical cleanup pending for committed deletion."
            )


@router.delete(
    "/vector-stores/{vector_store_id}/files/{file_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def detach_native_file(
    vector_store_id: str,
    file_id: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """Hide a managed attachment; retain its source and cleanup locator."""
    store = _require_store_access(vector_store_id, auth_key, VectorStoreDBService(db))
    detached = _storage_call(
        detach_association, db, store.user_id, vector_store_id, file_id
    )
    if not detached:
        raise HTTPException(status_code=404, detail="Vector store file not found.")
    db.commit()


@router.patch(
    "/vector-stores/{vector_store_id}/files/{file_id}",
    response_model=ValidationInterface.VectorStoreFileRead,
)
def update_file_status(
    file_status: ValidationInterface.VectorStoreFileUpdateStatus,
    vector_store_id: str = FastApiPath(...),
    file_id: str = FastApiPath(...),
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    service = VectorStoreDBService(db)
    store = _require_store_access(vector_store_id, auth_key, service)
    # Serialize the legacy status mutation with native ingestion admission and
    # claims. Native association status belongs exclusively to the lifecycle.
    require_mutable_user(db, store.user_id)
    locked_store = db.execute(
        select(VectorStore)
        .where(
            VectorStore.id == vector_store_id,
            VectorStore.user_id == store.user_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if (
        locked_store is None
        or locked_store.deleted_at is not None
        or locked_store.status == StoreStatus.deleted
    ):
        raise HTTPException(status_code=404, detail="Vector store not found.")
    file_id = _named_record(db, vector_store_id, file_id)
    row = db.execute(
        select(VectorStoreFile)
        .where(
            VectorStoreFile.id == file_id,
            VectorStoreFile.vector_store_id == vector_store_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if row is None or row.status == Status.deleted:
        raise HTTPException(status_code=404, detail="Vector store file not found.")
    if row.source_file_id is not None:
        raise HTTPException(
            status_code=409, detail="Native ingestion status is platform-managed."
        )
    return service.update_vector_store_file_status(
        file_id, file_status.status, file_status.error_message
    )


def _replay_raw_upload(data, store_id, receipt):
    # The verified request supplies all original file fields except server time.
    # Do not re-create deleted data or read a subsequently modified file.
    record = None
    if data.file:
        record = ValidationInterface.VectorStoreFileRead(
            id=_record_id(store_id, data.file.file_id),
            vector_store_id=store_id,
            file_name=data.file.file_name,
            file_path=data.file.file_path,
            status=data.file.status or ValidationInterface.StatusEnum.completed,
            meta_data=data.file.meta_data or {},
            processed_at=receipt.file_processed_at,
        )
    return VectorUpsertResult(
        status="success", points_inserted=len(data.vectors), file=record
    )


@router.post(
    "/vector-stores/{vector_store_id}/vectors", response_model=VectorUpsertResult
)
def upsert_vectors(
    data: VectorUpsert,
    vector_store_id: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
    idempotency_key: Annotated[
        list[str] | None,
        Header(
            alias="Idempotency-Key",
            description="One opaque key per logical raw upload. Reuse it only for retries of the same metered request.",
        ),
    ] = None,
):
    service = VectorStoreDBService(db)
    store = _require_store_access(vector_store_id, auth_key, service)
    store = _lock_store_for_write(db, store, vector_store_id)
    if getattr(store, "embedding_model", None) is not None:
        raise HTTPException(
            status_code=409, detail="Native stores do not accept raw vector writes."
        )
    shadow = os.environ.get("VECTOR_INVENTORY_SHADOW") == "1"
    batch_id = None
    if idempotency_key is not None:
        if (
            len(idempotency_key) != 1
            or not idempotency_key[0].strip()
            or len(idempotency_key[0]) > 255
        ):
            raise HTTPException(status_code=422, detail="Invalid Idempotency-Key.")
        batch_id, request_digest = raw_request_identity(store, idempotency_key[0], data)
        receipt = _storage_call(raw_receipt, db, batch_id, shadow=shadow)
        if receipt is not None:
            if receipt.request_digest != request_digest:
                raise HTTPException(
                    status_code=409,
                    detail="Idempotency-Key already used for a different upload.",
                )
            return _replay_raw_upload(data, store.id, receipt)
    if data.file is not None:  # before any point is written
        _refuse_a_kept_record(db, store.id, data.file.file_id)
    enrolled = _storage_call(
        require_metered, db, store.user_id, shadow=shadow, count=len(data.vectors)
    )
    if any(len(v) != store.vector_size for v in data.vectors):
        raise HTTPException(
            status_code=422, detail="Vector dimensions do not match store."
        )
    metadata = data.metadata
    if data.file:
        # File identity is server-enforced so vector deletion matches the DB record.
        metadata = [
            {
                **md,
                "file_id": data.file.file_id,
                "file_path": data.file.file_path,
                "file_name": data.file.file_name,
            }
            for md in metadata
        ]
    runtime = get_vector_runtime()
    if shadow:
        # Reconciliation and funding must be integrated before enabling billing.
        batch_id = batch_id or str(uuid.uuid4())
        evidence = []
        for txt, vec, md in zip(data.texts, data.vectors, metadata):
            payload = txt.encode("utf-8")
            packed = struct.pack(f"<{len(vec)}f", *vec)
            digest = hashlib.sha256(
                json.dumps(
                    [txt, md, data.vector_name], sort_keys=True, ensure_ascii=True
                ).encode()
                + packed
            ).hexdigest()
            path = md.get("file_path")
            if path is not None and not isinstance(path, str):
                raise HTTPException(status_code=422, detail="Invalid file path.")
            evidence.append((path, len(payload) + len(packed), digest))

        def record_points(point_ids):
            if len(point_ids) != len(evidence):
                raise RuntimeError("Raw publication count mismatch")
            points = []
            for point_id, (path, size, digest) in zip(point_ids, evidence):
                points.append(
                    dict(
                        payer=store.user_id,
                        store_id=store.id,
                        collection_name=store.collection_name,
                        point_id=str(point_id),
                        batch_id=batch_id,
                        file_path=path,
                        nbytes=size,
                        digest=digest,
                        kind="publish",
                    )
                )
            if enrolled is not None and len(points) > 1:
                record_raw_batch(db, points)
            else:
                for point in points:
                    record_raw(db, **point)

        try:
            # Reserve all enrolled growth before Qdrant receives any point.
            point_ids = (
                [str(uuid.uuid4()) for _ in evidence] if enrolled is not None else None
            )
            if point_ids is not None:
                record_points(point_ids)
            result = _storage_call(
                runtime.add_to_store,
                store.collection_name,
                data.texts,
                data.vectors,
                metadata,
                vector_name=data.vector_name,
                metered=True,
                **({"point_ids": point_ids} if point_ids is not None else {}),
            )
            if point_ids is None:
                record_points(result["point_ids"])
            elif result["point_ids"] != point_ids:
                raise RuntimeError("Raw publication identity mismatch")
            record = None
            if data.file:
                record = service.create_vector_store_file(
                    vector_store_id=vector_store_id,
                    **data.file.model_dump(exclude={"status", "file_id"}),
                    file_id=_record_id(vector_store_id, data.file.file_id),
                    status=data.file.status or ValidationInterface.StatusEnum.completed,
                    commit=False,
                )
            if idempotency_key is not None:
                save_raw_receipt(
                    db,
                    batch_id,
                    request_digest,
                    record.processed_at if record else None,
                )
            if enrolled is not None:
                # Physical publication may have crossed the funded boundary.
                require_read(db, store.user_id)
            db.commit()
        except StorageCreditUnavailable as exc:
            db.rollback()
            raise HTTPException(
                status_code=402, detail="Insufficient vector storage credit."
            ) from exc
        except StorageBridgeUnavailable as exc:
            db.rollback()
            raise HTTPException(
                status_code=503, detail="Vector storage funding unavailable."
            ) from exc
        except Exception:
            db.rollback()
            # Never delete on ambiguous commit. Unpublished marked points stay hidden.
            raise
        return VectorUpsertResult(
            status="success", points_inserted=len(evidence), file=record
        )
    result = _storage_call(
        runtime.add_to_store,
        store.collection_name,
        data.texts,
        data.vectors,
        metadata,
        vector_name=data.vector_name,
    )
    record = None
    if data.file:
        try:
            record = service.create_vector_store_file(
                vector_store_id=vector_store_id,
                **data.file.model_dump(exclude={"status", "file_id"}),
                file_id=_record_id(vector_store_id, data.file.file_id),
                status=data.file.status or ValidationInterface.StatusEnum.completed,
            )
        except Exception as exc:
            try:
                runtime.delete_points(store.collection_name, result["point_ids"])
            except Exception:
                logger.exception("Failed to compensate file vector insertion")
            raise HTTPException(
                status_code=500, detail="File metadata creation failed."
            ) from exc
    if not data.file:
        db.commit()
    return VectorUpsertResult(
        status="success", points_inserted=result["points_inserted"], file=record
    )


@router.post("/vector-stores/{vector_store_id}/search", response_model=list[VectorHit])
def search_vectors(
    data: VectorSearch | TextSearch,
    vector_store_id: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    service = VectorStoreDBService(db)
    store = _require_store_access(vector_store_id, auth_key, service)
    if isinstance(data, TextSearch):
        owner_id, collection_name = store.user_id, store.collection_name
        # Read-only HTTP authorization transaction: release the snapshot before
        # calling the encoder, which independently acquires the tenant lock.
        db.rollback()
        hits = _storage_call(
            query_text_store,
            get_vector_runtime(),
            owner_id=owner_id,
            store_id=vector_store_id,
            data=data,
            expected_collection=collection_name,
        )
    else:
        if len(data.query_vector) != store.vector_size:
            raise HTTPException(
                status_code=422, detail="Query dimensions do not match store."
            )
        hits = _storage_call(
            query_visible_store,
            get_vector_runtime(),
            owner_id=store.user_id,
            store_id=vector_store_id,
            **data.model_dump(),
        )
    return [
        {
            **hit,
            "vector_id": hit["id"],
            "meta_data": hit["metadata"],
            "store_id": vector_store_id,
        }
        for hit in hits
    ]
