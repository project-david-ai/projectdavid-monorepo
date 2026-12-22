from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query
from projectdavid_common.utilities.logging_service import LoggingUtility
from sqlalchemy import text
from sqlalchemy.orm import Session

from src.api.entities_api.dependencies import get_db

logging_utility = LoggingUtility()
router = APIRouter()


@router.get("/health", tags=["Health"])
def health_check(
    check_storage: bool = Query(
        False, description="When true, also verify active durable storage connectivity."
    ),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """
    Check application health by verifying database connectivity and optionally storage.
    """
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        logging_utility.error(f"Health check failed: {exc}")

        raise HTTPException(
            status_code=500,
            detail="Database connection failed.",
        ) from exc

    if not check_storage:
        logging_utility.info("Health check passed.")
        return {
            "database": True,
            "status": "healthy",
        }

    from projectdavid_services.storage import check_storage_health

    try:
        storage_ok, backend_name = check_storage_health()
    except Exception as exc:
        logging_utility.error("Storage health check failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="Storage backend unavailable.",
        ) from exc

    if not storage_ok:
        logging_utility.error(
            "Storage health check returned unhealthy for backend=%s", backend_name
        )
        raise HTTPException(
            status_code=503,
            detail="Storage backend unavailable.",
        )

    logging_utility.info("Health check passed (storage backend=%s).", backend_name)
    return {
        "database": True,
        "storage": True,
        "backend": backend_name,
        "status": "healthy",
    }
