import json
import logging
import time
from copy import deepcopy
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from projectdavid_common import UtilsInterface, ValidationInterface
from sqlalchemy import and_, exists, or_
from sqlalchemy.orm import Session

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.models.models import Message, Scratchpad, Thread, User
from src.api.entities_api.services import (
    coding_git,
    coding_workspaces,
    conversation_cleanup,
)
from src.api.entities_api.services.erasure_state import fence_write, refuse_erasing
from src.api.entities_api.utilities.cache_utils import (
    get_sync_message_cache,
    get_sync_scratchpad_cache,
)

logger = logging.getLogger(__name__)
validator = ValidationInterface()

#: The most threads one page of a listing holds, and what a listing without ``limit`` answers.
THREAD_PAGE_MAX = 10_000


class ThreadService:
    """CRUD logic for Thread objects."""

    def __init__(self):
        pass

    # ──────────────────────────────────────────────────────────
    # Ownership guard  (mirrors AssistantService._assert_owner)
    # ──────────────────────────────────────────────────────────

    @staticmethod
    def _is_reader(db_thread: Thread, user_id: str) -> bool:
        """
        True when *user_id* is the owner or a participant of *db_thread*.

        These are the only callers to whom the thread's existence is no secret,
        so they are the only ones a refusal may say "forbidden" to (INV-IAM-08).
        """
        if not user_id:
            return False
        if db_thread.owner_id == user_id:
            return True
        return any(user.id == user_id for user in db_thread.participants)

    @staticmethod
    def _assert_owner(db_thread: Thread, user_id: str) -> None:
        """
        Raise unless *user_id* is the canonical owner of *db_thread*.

        A caller who is neither the owner nor a participant gets exactly the
        answer for an id that does not exist (404 "Thread not found"), so a
        change never confirms that another tenant's thread exists (INV-IAM-08).
        A participant already knows the thread exists and may read it, so a
        participant who is not the owner is told the truth (403).

        A thread without an owner, such as one that the erasure of its owner kept
        for its participants, is changed, deleted and run on by nobody
        (INV-CNV-01): a right to read never becomes a right to manage.
        """
        if db_thread.owner_id is not None:
            if db_thread.owner_id == user_id:
                return

        if ThreadService._is_reader(db_thread, user_id):
            raise HTTPException(
                status_code=403,
                detail="You do not have permission to modify this thread.",
            )
        raise HTTPException(status_code=404, detail="Thread not found")

    @staticmethod
    def _assert_reader(db_thread: Thread, user_id: str) -> None:
        """
        Raise the missing-thread 404 unless *user_id* may read *db_thread*.

        The owner and the participants read a thread. Anyone else gets the same
        answer as for an id that does not exist, so a read never confirms that
        another tenant's thread exists.
        """
        if ThreadService._is_reader(db_thread, user_id):
            return
        raise HTTPException(status_code=404, detail="Thread not found")

    # ──────────────────────────────────────────────────────────
    # Public CRUD
    # ──────────────────────────────────────────────────────────

    def create_thread(
        self,
        thread: validator.ThreadCreate,
        user_id: str,  # ← NEW: canonical owner
    ) -> validator.ThreadReadDetailed:
        """Create a new thread, record the creator as owner, and attach participants."""
        # A thread created without participants has only its creator.
        with SessionLocal() as db:
            named = list(thread.participant_ids or [])
            fence_write(db, user_id, named)
            participants = self._resolve_participants(db, named, user_id)
            refuse_erasing(db, named)

            db_thread = Thread(
                id=UtilsInterface.IdentifierService.generate_thread_id(),
                created_at=int(time.time()),
                # The metadata the client sent is stored, not acknowledged and dropped.
                meta_data=deepcopy(thread.meta_data or {}),
                object="thread",
                tool_resources=json.dumps({}),
                owner_id=user_id,  # ← set canonical owner at creation time
            )
            db.add(db_thread)
            for user in participants:
                db_thread.participants.append(user)

            db.commit()
            db.refresh(db_thread)
            return self._create_thread_read_detailed(db_thread, user_id)

    def get_thread(
        self,
        thread_id: str,
        *,
        user_id: str,
    ) -> validator.ThreadReadDetailed:
        """Return the thread to its owner or a participant; anyone else gets 404."""
        with SessionLocal() as db:
            db_thread = self._get_thread_or_404(thread_id, db)
            self._assert_reader(db_thread, user_id)
            return self._create_thread_read_detailed(db_thread, user_id)

    def delete_thread(
        self,
        thread_id: str,
        user_id: str,  # ← NEW: ownership required to delete
    ) -> validator.ThreadDeleted:
        logger.info("Deleting thread and clearing history: %s", thread_id)
        with SessionLocal() as db:
            try:
                fence_write(db, user_id)
                # Locked, so that a second request to delete it waits and then finds it gone.
                db_thread = self._get_thread_or_404(thread_id, db, lock=True)

                # ── Ownership check ──────────────────────────────────────────
                self._assert_owner(db_thread, user_id)

                # 1. DB Cleanup
                owner_id = db_thread.owner_id
                # The thread's Scratchpads go with its row; their keys are removed below.
                scratchpads = (
                    db.query(Scratchpad.owner_id, Scratchpad.id)
                    .filter(Scratchpad.thread_id == thread_id)
                    .all()
                )
                db.query(Message).filter(Message.thread_id == thread_id).delete()
                # The workspace's repository binding goes with its thread (spec 016 2c).
                coding_git.delete_binding(db, thread_id)
                db_thread.participants = []
                db.delete(db_thread)
                db.commit()

                # The thread's coding workspace goes with it, without waiting; one that a
                # session still works on is removed by its retention (spec 016).
                coding_workspaces.delete_after_thread(owner_id, thread_id)

                # What the conversation left in the records of its Runs goes now; what cannot
                # go yet, the thread purge takes within the hour (INV-RUN-24).
                try:
                    conversation_cleanup.forget_conversation(thread_id, owner_id)
                except Exception as e:
                    logger.error(
                        "The Runs of deleted thread %s keep their content for now: %s",
                        thread_id,
                        type(e).__name__,
                    )

                # 2. Cache Invalidation
                try:
                    msg_cache = get_sync_message_cache()
                    msg_cache.delete_history_sync(thread_id)
                    logger.info(f"Invalidated message cache for thread: {thread_id}")
                except Exception as e:
                    logger.error(f"Failed to invalidate message cache: {e}")

                # The working memory goes with the thread (spec 003 FR-016).
                try:
                    get_sync_scratchpad_cache().forget_thread_sync(
                        thread_id, scratchpads
                    )
                except Exception as e:
                    logger.error(
                        "Failed to remove the scratchpad keys of thread %s: %s",
                        thread_id,
                        type(e).__name__,
                    )

                return validator.ThreadDeleted(id=thread_id)

            except HTTPException:
                raise
            except Exception as e:
                db.rollback()
                logger.error("Error deleting thread: %s", str(e))
                raise HTTPException(status_code=500, detail="Delete failed")

    def list_threads_by_user(
        self,
        user_id: str,
        *,
        limit: int = THREAD_PAGE_MAX,
        after: Optional[str] = None,
        include_shared: bool = False,
    ) -> List[str]:
        with SessionLocal() as db:
            listed = self._listed(db.query(Thread), user_id, include_shared)
            threads = self._page(db, listed, user_id, limit, after, include_shared)
            return [thread.id for thread in threads.all()]

    def list_thread_records_by_user(
        self,
        user_id: str,
        *,
        limit: int = THREAD_PAGE_MAX,
        after: Optional[str] = None,
        include_shared: bool = False,
    ) -> List[validator.ThreadRead]:
        """Return thread records with durable conversation materialization state."""
        with SessionLocal() as db:
            materialized_exists = (
                exists()
                .where(Message.thread_id == Thread.id)
                .where(Message.role == "user")
            )

            listed = self._listed(
                db.query(Thread, materialized_exists.label("materialized")),
                user_id,
                include_shared,
            )
            rows = self._page(db, listed, user_id, limit, after, include_shared).all()

            return [
                self._create_thread_read(
                    thread,
                    materialized=bool(materialized),
                )
                for thread, materialized in rows
            ]

    def update_thread_metadata(
        self,
        thread_id: str,
        new_metadata: Dict[str, Any],
        user_id: str,  # ← NEW
    ) -> validator.ThreadReadDetailed:
        with SessionLocal() as db:
            fence_write(db, user_id)
            db_thread = self._get_thread_or_404(thread_id, db)

            # ── Ownership check ──────────────────────────────────────────────
            self._assert_owner(db_thread, user_id)

            current_metadata = self._ensure_dict(db_thread.meta_data)
            merged_metadata = self._merge_metadata(
                current_metadata,
                new_metadata,
            )

            # Thread.meta_data is a plain JSON column rather than MutableDict.
            # Assign a fresh object so SQLAlchemy always observes the update.
            db_thread.meta_data = merged_metadata
            db.commit()
            db.refresh(db_thread)
            return self._create_thread_read_detailed(db_thread, user_id)

    def update_thread(
        self,
        thread_id: str,
        thread_update: validator.ThreadUpdate,
        user_id: str,  # ← NEW
    ) -> validator.ThreadReadDetailed:
        with SessionLocal() as db:
            update_data = thread_update.dict(exclude_unset=True)
            # The names of what changes, never the values: metadata is the tenant's own text.
            logger.info(
                "Updating thread %s, fields: %s", thread_id, sorted(update_data)
            )
            named = list(update_data.get("participant_ids") or [])
            fence_write(db, user_id, named)
            db_thread = self._get_thread_or_404(thread_id, db)

            # ── Ownership check ──────────────────────────────────────────────
            self._assert_owner(db_thread, user_id)
            refuse_erasing(db, named)

            if "meta_data" in update_data and update_data["meta_data"] is not None:
                # Thread.meta_data is a plain JSON column: mutating the stored dict in
                # place is invisible to the ORM, so assign a new one.
                db_thread.meta_data = {
                    **self._ensure_dict(db_thread.meta_data),
                    **update_data["meta_data"],
                }

            if (
                "tool_resources" in update_data
                and update_data["tool_resources"] is not None
            ):
                db_thread.tool_resources = update_data["tool_resources"]

            if update_data.get("participant_ids") is not None:
                # The owner's list replaces the participants; the owner always stays one.
                db_thread.participants = self._resolve_participants(
                    db, update_data["participant_ids"], user_id
                )

            # Only the three fields above are applied: a field added to ThreadUpdate
            # later is not written to the row (the owner is never reassigned by an update).
            db.commit()
            db.refresh(db_thread)
            logger.info(f"Successfully updated thread with id: {thread_id}")
            return self._create_thread_read_detailed(db_thread, user_id)

    # ──────────────────────────────────────────────────────────
    # Internal helpers
    # ──────────────────────────────────────────────────────────

    @staticmethod
    def _resolve_participants(
        db: Session, participant_ids: List[str], creator_id: str
    ) -> List[User]:
        """The users a thread holds: the ids given, each of which must exist, and the creator.

        A repeated id counts once. The creator is always a participant, whether or not the
        list names them.
        """
        wanted = list(dict.fromkeys(participant_ids))
        users = db.query(User).filter(User.id.in_(wanted)).all() if wanted else []
        if len(users) != len(wanted):
            raise HTTPException(status_code=400, detail="Invalid user IDs")

        creator = db.query(User).filter(User.id == creator_id).first()
        if not creator:
            raise HTTPException(status_code=404, detail="Owning user not found")

        held = {user.id: user for user in users}
        held[creator_id] = creator  # idempotent creator inclusion
        return list(held.values())

    @staticmethod
    def _listed(query: Any, user_id: str, include_shared: bool) -> Any:
        """``query`` narrowed to the threads of ``user_id``'s list.

        A thread's owner names its participants and needs nobody's consent to do it, so a
        user's list holds the threads the user owns: another account can put nothing in it.
        ``include_shared`` adds the threads that the user takes part in, for a caller that
        asks to see what others share with it.
        """
        if include_shared:
            return query.join(Thread.participants).filter(User.id == user_id)
        return query.filter(Thread.owner_id == user_id)

    @staticmethod
    def _page(
        db: Session,
        listed: Any,
        user_id: str,
        limit: int,
        after: Optional[str],
        include_shared: bool,
    ) -> Any:
        """One page of a listing of ``user_id``'s threads: the newest first, ``limit`` at most,
        from behind the thread ``after``, which must be one of the same list."""
        if after is not None:
            cursor = (
                ThreadService._listed(
                    db.query(Thread.created_at), user_id, include_shared
                )
                .filter(Thread.id == after)
                .first()
            )
            if cursor is None:
                raise HTTPException(status_code=404, detail="Thread not found")
            listed = listed.filter(
                or_(
                    Thread.created_at < cursor.created_at,
                    and_(Thread.created_at == cursor.created_at, Thread.id < after),
                )
            )
        return listed.order_by(Thread.created_at.desc(), Thread.id.desc()).limit(limit)

    def _get_thread_or_404(
        self, thread_id: str, db: Session, *, lock: bool = False
    ) -> Thread:
        found = db.query(Thread).filter(Thread.id == thread_id)
        db_thread = (found.with_for_update() if lock else found).first()
        if not db_thread:
            raise HTTPException(status_code=404, detail="Thread not found")
        return db_thread

    @staticmethod
    def _ensure_dict(value: Any) -> Dict[str, Any]:
        if value is None:
            return {}
        if isinstance(value, dict):
            return value
        if isinstance(value, str):
            try:
                return json.loads(value)
            except (TypeError, ValueError):
                return {}
        return {}

    @classmethod
    def _merge_metadata(
        cls,
        current: Dict[str, Any],
        patch: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Recursively merge a metadata patch into a newly allocated mapping."""
        merged = deepcopy(cls._ensure_dict(current))
        for key, value in patch.items():
            existing = merged.get(key)
            if isinstance(existing, dict) and isinstance(value, dict):
                merged[key] = cls._merge_metadata(existing, value)
            else:
                merged[key] = deepcopy(value)
        return merged

    def _create_thread_read(
        self,
        db_thread: Thread,
        *,
        materialized: bool | None = None,
    ) -> validator.ThreadRead:
        return validator.ThreadRead(
            id=db_thread.id,
            created_at=db_thread.created_at,
            meta_data=self._ensure_dict(db_thread.meta_data),
            object=db_thread.object,
            tool_resources=self._ensure_dict(db_thread.tool_resources),
            owner_id=db_thread.owner_id,
            materialized=materialized,
        )

    def _create_thread_read_detailed(
        self, db_thread: Thread, viewer_id: Optional[str] = None
    ) -> validator.ThreadReadDetailed:
        # A user's email and name go to that user alone: naming somebody's id in a thread
        # must not tell their profile (INV-IAM-14). Administrators read profiles through
        # the users routes.
        participants = [
            (
                ValidationInterface.UserBase.from_orm(user)
                if user.id == viewer_id
                else ValidationInterface.UserBase(id=user.id)
            )
            for user in db_thread.participants
        ]
        return validator.ThreadReadDetailed(
            id=db_thread.id,
            created_at=db_thread.created_at,
            meta_data=self._ensure_dict(db_thread.meta_data),
            object=db_thread.object,
            tool_resources=self._ensure_dict(db_thread.tool_resources),
            owner_id=db_thread.owner_id,
            participants=participants,
        )
