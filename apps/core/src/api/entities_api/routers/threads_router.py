import logging
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from projectdavid_common import ValidationInterface
from sqlalchemy.orm import Session

from src.api.entities_api.dependencies import get_api_key, get_db
from src.api.entities_api.models.models import ApiKey as ApiKeyModel
from src.api.entities_api.services.threads_service import THREAD_PAGE_MAX, ThreadService

router = APIRouter(
    prefix="/threads",
    tags=["Threads"],
    responses={404: {"description": "Thread not found"}},
)
validator = ValidationInterface()
logger = logging.getLogger(__name__)

#: A page of a thread listing: the newest first, ``after`` names the last one of the page before.
PageLimit = Annotated[int, Query(ge=1, le=THREAD_PAGE_MAX)]


def _own_user_id(path_user_id: str, auth_key: ApiKeyModel) -> str:
    """The user a listing is for: the key's own user, whatever the path names.

    The listing routes carry a user id in the path for the sake of existing clients,
    but the key decides whose threads are listed. Any other id, an existing user's or
    not, gets the same 404, so a listing never confirms that another tenant exists.
    """
    if path_user_id != auth_key.user_id:
        raise HTTPException(status_code=404, detail="User not found")
    return auth_key.user_id


@router.post("", response_model=ValidationInterface.ThreadReadDetailed)
def create_thread(
    thread: ValidationInterface.ThreadCreate,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    logger.info(f"[{auth_key.user_id}] Creating thread")
    participant_ids = thread.participant_ids or [auth_key.user_id]
    thread_in = ValidationInterface.ThreadCreate(
        participant_ids=participant_ids, meta_data=thread.meta_data
    )
    try:
        return ThreadService().create_thread(
            thread_in, user_id=auth_key.user_id
        )  # ← FIXED
    except HTTPException:
        # The service's refusals (400 for an unknown participant) reach the client as they are.
        raise
    except Exception as e:
        logger.error(f"Error creating thread: {e}")
        raise HTTPException(status_code=500, detail="Failed to create thread")


@router.get("/{thread_id}", response_model=ValidationInterface.ThreadReadDetailed)
def get_thread(
    thread_id: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    logger.info(f"[{auth_key.user_id}] Fetching thread: {thread_id}")
    # Only the owner and the participants read a thread; anyone else gets 404.
    return ThreadService().get_thread(thread_id, user_id=auth_key.user_id)


@router.delete("/{thread_id}", response_model=ValidationInterface.ThreadDeleted)
def delete_thread(
    thread_id: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    logger.info(f"[{auth_key.user_id}] Deleting thread: {thread_id}")
    return ThreadService().delete_thread(thread_id, user_id=auth_key.user_id)  # ← FIXED


@router.get("/user/{user_id}", response_model=list[str])
def list_user_threads(
    user_id: str,
    limit: PageLimit = THREAD_PAGE_MAX,
    after: Optional[str] = None,
    include_shared: bool = False,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """The key's own threads. ``include_shared`` adds those that others share with it."""
    logger.info(f"[{auth_key.user_id}] Listing threads for user {user_id}")
    return ThreadService().list_threads_by_user(
        _own_user_id(user_id, auth_key),
        limit=limit,
        after=after,
        include_shared=include_shared,
    )


@router.get(
    "/user/{user_id}/records",
    response_model=list[ValidationInterface.ThreadRead],
)
def list_user_thread_records(
    user_id: str,
    limit: PageLimit = THREAD_PAGE_MAX,
    after: Optional[str] = None,
    include_shared: bool = False,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """The key's own threads. ``include_shared`` adds those that others share with it."""
    logger.info(f"[{auth_key.user_id}] Listing thread records for user {user_id}")
    return ThreadService().list_thread_records_by_user(
        _own_user_id(user_id, auth_key),
        limit=limit,
        after=after,
        include_shared=include_shared,
    )


@router.put(
    "/{thread_id}/metadata", response_model=ValidationInterface.ThreadReadDetailed
)
def update_thread_metadata(
    thread_id: str,
    metadata: dict,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    logger.info(f"[{auth_key.user_id}] Updating metadata for thread {thread_id}")
    return ThreadService().update_thread_metadata(  # ← FIXED
        thread_id, metadata, user_id=auth_key.user_id
    )


@router.put("/{thread_id}", response_model=ValidationInterface.ThreadReadDetailed)
def update_thread(
    thread_id: str,
    thread_update: ValidationInterface.ThreadUpdate,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    logger.info(f"[{auth_key.user_id}] Updating thread {thread_id}")
    return ThreadService().update_thread(  # ← FIXED
        thread_id, thread_update, user_id=auth_key.user_id
    )
