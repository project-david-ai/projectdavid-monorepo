import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from projectdavid_common import ValidationInterface
from projectdavid_common.schemas.enums import StatusEnum
from sqlalchemy.orm import Session

from src.api.training.db.database import get_db
from src.api.training.dependencies import get_current_user_id
from src.api.training.services.dataset_service import DatasetService
from src.api.training.services.limits import MAX_PAGE

# src/api/training/routers/datasets_router.py


logger = logging.getLogger(__name__)

router = APIRouter()


# ---------------------------------------------------------------------------
# POST /v1/datasets
# ---------------------------------------------------------------------------


@router.post(
    "/",
    response_model=ValidationInterface.DatasetRead,
    status_code=201,
    summary="Register a dataset by file_id",
)
def create_dataset_endpoint(
    payload: ValidationInterface.DatasetCreate,
    user_id: str = Depends(get_current_user_id),
    db: Session = Depends(get_db, scope="function"),
):
    logger.info(
        "POST /datasets — user=%s name=%s format=%s file_id=%s",
        user_id,
        payload.name,
        payload.format,
        payload.file_id,
    )
    dataset = DatasetService(db).create(
        user_id=user_id,
        name=payload.name,
        fmt=payload.format,
        file_id=payload.file_id,
        description=payload.description,
        filename=getattr(payload, "filename", None),
    )
    return ValidationInterface.DatasetRead.model_validate(dataset)


# ---------------------------------------------------------------------------
# GET /v1/datasets
# ---------------------------------------------------------------------------


@router.get(
    "/",
    response_model=ValidationInterface.DatasetList,
    summary="List datasets for the current user",
)
def list_datasets_endpoint(
    status: Optional[str] = None,
    limit: int = Query(50, ge=1, le=MAX_PAGE),
    offset: int = Query(0, ge=0),
    user_id: str = Depends(get_current_user_id),
    db: Session = Depends(get_db, scope="function"),
):
    status_filter = None
    if status:
        try:
            status_filter = StatusEnum(status)
        except ValueError:
            raise HTTPException(
                status_code=422, detail=f"Invalid status value '{status}'."
            )

    service = DatasetService(db)
    datasets = service.list(
        user_id=user_id, status=status_filter, limit=limit, offset=offset
    )
    return ValidationInterface.DatasetList(
        data=[ValidationInterface.DatasetRead.model_validate(d) for d in datasets],
        total=service.count(user_id, status_filter),
    )


# ---------------------------------------------------------------------------
# GET /v1/datasets/{dataset_id}
# ---------------------------------------------------------------------------


@router.get(
    "/{dataset_id}",
    response_model=ValidationInterface.DatasetRead,
    summary="Retrieve a dataset record",
)
def get_dataset_endpoint(
    dataset_id: str,
    user_id: str = Depends(get_current_user_id),
    db: Session = Depends(get_db, scope="function"),
):
    dataset = DatasetService(db).get(dataset_id=dataset_id, user_id=user_id)
    return ValidationInterface.DatasetRead.model_validate(dataset)


# ---------------------------------------------------------------------------
# POST /v1/datasets/{dataset_id}/prepare
# ---------------------------------------------------------------------------


@router.post(
    "/{dataset_id}/prepare",
    summary="Validate format and compute train/eval split",
)
async def prepare_dataset_endpoint(
    dataset_id: str,
    user_id: str = Depends(get_current_user_id),
    db: Session = Depends(get_db, scope="function"),
):
    return DatasetService(db).prepare(dataset_id=dataset_id, user_id=user_id)


# ---------------------------------------------------------------------------
# DELETE /v1/datasets/{dataset_id}
# ---------------------------------------------------------------------------


@router.delete(
    "/{dataset_id}",
    response_model=ValidationInterface.DatasetDeleted,
    summary="Delete a dataset (soft by default; ?hard=true cascades to storage)",
)
def delete_dataset_endpoint(
    dataset_id: str,
    hard: bool = Query(
        False,
        description=(
            "If true, permanently remove the dataset, its File/FileStorage DB rows, "
            "and the physical .jsonl on Samba. Default is soft-delete (reversible)."
        ),
    ),
    user_id: str = Depends(get_current_user_id),
    db: Session = Depends(get_db, scope="function"),
):
    result = DatasetService(db).delete(
        dataset_id=dataset_id,
        user_id=user_id,
        hard=hard,
    )
    return ValidationInterface.DatasetDeleted(**result)
