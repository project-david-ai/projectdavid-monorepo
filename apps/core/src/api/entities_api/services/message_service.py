# src/api/entities_api/services/message_service.py
import json
import logging
import time
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from fastapi import HTTPException
from projectdavid_common import UtilsInterface, ValidationInterface
from projectdavid_orm import File
from sqlalchemy import or_
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.harness import hooks as harness_hooks
from src.api.entities_api.harness.errors import HarnessFenced
from src.api.entities_api.models.models import Action, Assistant, Message, Run, Thread
from src.api.entities_api.services import reply_reasoning
from src.api.entities_api.services.assistant_access import assert_assistant_access
from src.api.entities_api.services.erasure_state import fence_write
from src.api.entities_api.services.storable_values import refuse_unstorable
from src.api.entities_api.services.threads_service import ThreadService
from src.api.entities_api.services.web_media_selection import (
    resolve_media_records,
    selected_media_ids,
)

if TYPE_CHECKING:
    from src.api.entities_api.services.coding_condensation import Turn

validator = ValidationInterface()
logger = logging.getLogger(__name__)

# How long the engine waits before it writes a reply again after a fault of the database that
# passes (INV-CNV-11).
_SAVE_WAITS = (0.5, 2.0)

#: The most messages one page of the message list holds.
MESSAGE_PAGE_MAX = 1000
#: The most messages the formatted view answers, and what it answers without ``limit``.
FORMATTED_PAGE_MAX = 10_000


def _passes(exc: Exception) -> bool:
    """A fault of the database that the next try may not meet."""
    return isinstance(exc, DBAPIError) and (
        exc.connection_invalidated
        or isinstance(exc, (OperationalError, InterfaceError))
    )


class MessageService:
    def __init__(self):
        self.message_chunks: Dict[str | tuple[str, str], List[str]] = {}
        logger.info(f"Initialized MessageService. Source: {__file__}")

    # ──────────────────────────────────────────────────────────────────────────
    #  Internal helpers
    # ──────────────────────────────────────────────────────────────────────────

    def _prepare_for_read(self, db_msg: Message) -> Message:
        """Ensure meta_data is a dict before Pydantic validation."""
        if isinstance(db_msg.meta_data, str):
            try:
                db_msg.meta_data = json.loads(db_msg.meta_data)
            except (TypeError, ValueError, json.JSONDecodeError):
                db_msg.meta_data = {}
        elif db_msg.meta_data is None:
            db_msg.meta_data = {}
        return db_msg

    def _project_message_reads(self, db, messages, thread_id, user_id):
        """Public history only: do not put generated attachments in the LLM cache."""
        from src.api.entities_api.services.generated_artifact_history import (
            project_generated_attachments,
        )

        reads = [
            validator.MessageRead.model_validate(self._prepare_for_read(message))
            for message in messages
        ]
        projected = project_generated_attachments(
            db, messages, thread_id=thread_id, owner_id=user_id
        )
        for index, read in enumerate(reads):
            artifacts = projected.get(read.id)
            if not artifacts:
                continue
            ids = {artifact["file_id"] for artifact in artifacts}
            attachments = [
                item for item in read.attachments if item.get("file_id") not in ids
            ]
            reads[index] = read.model_copy(
                update={"attachments": attachments + artifacts}
            )
        return reads

    def _assert_thread_owner(self, db: Any, thread_id: str, user_id: str) -> "Thread":
        """
        The thread, for its owner. Messages are the owner's alone.

        A caller who is neither the owner nor a participant gets exactly the answer
        for a thread that does not exist (404), so a message call never confirms that
        another tenant's thread exists (INV-IAM-08). A participant can read the thread,
        knows it exists, and is told the truth (403).
        """
        db_thread = db.query(Thread).filter(Thread.id == thread_id).first()
        if not db_thread:
            raise HTTPException(status_code=404, detail="Thread not found")
        if db_thread.owner_id != user_id:
            if not ThreadService._is_reader(db_thread, user_id):
                raise HTTPException(status_code=404, detail="Thread not found")
            raise HTTPException(
                status_code=403,
                detail="You do not have permission to access this thread.",
            )
        return db_thread

    @staticmethod
    def _owned_attachment_exists(db: Any, file_id: str, user_id: str) -> bool:
        """Resolve only non-deleted file references belonging to the thread owner."""
        if not user_id:
            return False
        return (
            db.query(File.id)
            .filter(
                File.id == file_id,
                File.user_id == user_id,
                File.deleted_at.is_(None),
            )
            .first()
            is not None
        )

    @staticmethod
    def _assert_attachment_owners(
        db: Any,
        attachments: List[Dict[str, Any]],
        user_id: str,
    ) -> None:
        """Authorize customer-supplied file references before persistence."""
        for attachment in attachments:
            file_id = attachment.get("file_id")

            if not file_id:
                if attachment.get("type") == "image":
                    raise HTTPException(
                        status_code=422,
                        detail="Image attachment requires a file_id.",
                    )
                continue

            if not MessageService._owned_attachment_exists(db, file_id, user_id):
                raise HTTPException(
                    status_code=404,
                    detail="Attachment file not found.",
                )

    def _assert_message_owner(
        self, db: Any, message_id: str, user_id: str
    ) -> "Message":
        """
        The message, for the owner of its thread.

        Anyone who is neither that owner nor a participant of the thread gets exactly
        the answer for a message that does not exist (404), so a message id never
        confirms that another tenant's message exists (INV-IAM-08). A participant can
        read the thread, knows the message may exist, and is told the truth (403).
        """
        db_message = db.query(Message).filter(Message.id == message_id).first()
        if not db_message:
            raise HTTPException(status_code=404, detail="Message not found")
        db_thread = db.query(Thread).filter(Thread.id == db_message.thread_id).first()
        if db_thread is not None and db_thread.owner_id == user_id:
            return db_message
        if db_thread is not None and ThreadService._is_reader(db_thread, user_id):
            raise HTTPException(
                status_code=403,
                detail="You do not have permission to access this message.",
            )
        raise HTTPException(status_code=404, detail="Message not found")

    @staticmethod
    def _vision_attachment_limits(db, messages, user_id):
        """Authorize and budget all image occurrences before any storage reads."""
        from src.api.entities_api.clients.managed_vision import (
            MAX_IMAGE_BYTES,
            MAX_IMAGES,
            MAX_TOTAL_BYTES,
        )

        limits = {}
        count = total = 0
        for message in messages:
            if message.role in ("assistant", "tool"):
                continue  # These roles are not hydrated by the formatter.
            for attachment in message.attachments or []:
                if attachment.get("type") != "image":
                    continue
                count += 1
                if count > MAX_IMAGES:
                    raise HTTPException(
                        status_code=422, detail="Too many images in context."
                    )
                file_id = attachment.get("file_id")
                if message.role != "user" or not user_id or not file_id:
                    raise HTTPException(
                        status_code=422,
                        detail="Image attachment unavailable or invalid.",
                    )
                if file_id not in limits:
                    row = (
                        db.query(File.bytes)
                        .filter(
                            File.id == file_id,
                            File.user_id == user_id,
                            File.deleted_at.is_(None),
                        )
                        .first()
                    )
                    size = row[0] if row is not None else None
                    if (
                        not isinstance(size, int)
                        or isinstance(size, bool)
                        or not 0 < size <= MAX_IMAGE_BYTES
                    ):
                        raise HTTPException(
                            status_code=422,
                            detail="Image attachment unavailable or invalid.",
                        )
                    limits[file_id] = size
                total += limits[file_id]
                if total > MAX_TOTAL_BYTES:
                    raise HTTPException(
                        status_code=422, detail="Image context exceeds storage limit."
                    )
        return limits

    def _hydrate_attachments(
        self,
        db: Any,
        text_content: str,
        attachments: List[Dict[str, Any]],
        *,
        user_id: Optional[str],
        strict_images: bool = False,
        image_byte_limits: Optional[Dict[str, int]] = None,
    ) -> Any:
        """
        Resolve file_ids → base64 and return a Qwen multimodal content array:

            [
                {"type": "text",  "text":  "<original message text>"},
                {"type": "image", "image": "data:image/jpeg;base64,..."},
                ...
            ]

        Strict callers reject missing, foreign or invalid images. Legacy callers
        retain best-effort hydration; unsupported bytes are never labelled JPEG.
        A thread without an authoritative owner cannot hydrate attachments.

        NOTE: called ONLY at LLM consumption time — never when populating Redis.
        """
        from src.api.entities_api.services.file_service import FileService

        image_attachments = [a for a in (attachments or []) if a.get("type") == "image"]
        if not image_attachments:
            return text_content

        def unavailable():
            if strict_images:
                raise HTTPException(
                    status_code=422, detail="Image attachment unavailable or invalid."
                )
            logger.warning("Image attachment unavailable or invalid; skipping.")

        if not user_id:
            unavailable()
            return text_content

        file_svc = FileService(db)
        content_blocks: List[Dict[str, Any]] = [{"type": "text", "text": text_content}]

        resolved = 0
        for attachment in image_attachments:
            file_id = attachment.get("file_id")
            if not file_id or not self._owned_attachment_exists(db, file_id, user_id):
                unavailable()
                continue

            try:
                if strict_images:
                    from src.api.entities_api.clients.managed_vision import (
                        MAX_IMAGE_BYTES,
                    )

                    max_bytes = (
                        image_byte_limits[file_id]
                        if image_byte_limits is not None
                        else MAX_IMAGE_BYTES
                    )
                    b64 = file_svc.get_file_as_base64(
                        file_id, user_id=user_id, max_bytes=max_bytes
                    )
                else:
                    b64 = file_svc.get_file_as_base64(file_id, user_id=user_id)
            except HTTPException:
                unavailable()
                continue

            if not b64:
                unavailable()
                continue

            try:
                mime = _detect_mime_from_b64(b64)
            except ValueError:
                unavailable()
                continue

            content_blocks.append(
                {"type": "image", "image": f"data:{mime};base64,{b64}"}
            )
            resolved += 1

        if resolved == 0:
            logger.warning(
                "_hydrate_attachments: no attachments available, returning plain text."
            )
            return text_content

        return content_blocks

    def _format_messages_from_db(
        self,
        messages: List[Message],
        hydrate_images: bool = False,
        include_attachments: bool = False,
        db: Any = None,
        *,
        user_id: Optional[str] = None,
        strict_images: bool = False,
        with_reasoning: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Shared formatting loop used by all three paths:

        hydrate_images=False, include_attachments=False
            → plain text content, no attachment metadata
            → used by legacy callers that don't need image support

        hydrate_images=False, include_attachments=True
            → plain text content + attachments:[{type, file_id}] preserved
            → CACHE PATH — Redis stores lean file_id refs, never base64

        hydrate_images=True, include_attachments=False
            → file_ids resolved to base64 Qwen content arrays
            → LLM PATH — called at LLM consumption time only
            → db and authoritative thread owner must be provided

        with_reasoning: the engine's contexts get a reply's kept reasoning as a key of its
        own, which a worker passes on only to the provider that wants it back.
        """
        from src.api.entities_api.services.generated_artifact_history import (
            is_artifact_recovery_message,
        )

        formatted_messages: List[Dict[str, Any]] = []
        messages = [m for m in messages if not is_artifact_recovery_message(m)]
        image_byte_limits = None
        if hydrate_images and strict_images:
            image_byte_limits = self._vision_attachment_limits(db, messages, user_id)

        for db_message in messages:
            role = db_message.role

            if role == "tool":
                formatted_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": db_message.tool_call_id,
                        "content": db_message.content,
                    }
                )
                continue

            if role == "assistant":
                try:
                    parsed = json.loads(db_message.content)
                    is_tool_list = (
                        isinstance(parsed, list)
                        and len(parsed) > 0
                        and all(isinstance(i, dict) and "function" in i for i in parsed)
                    )
                    if is_tool_list:
                        formatted_messages.append(
                            {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": parsed,
                            }
                        )
                    else:
                        formatted_messages.append(
                            {"role": "assistant", "content": db_message.content}
                        )
                except (json.JSONDecodeError, TypeError):
                    formatted_messages.append(
                        {"role": "assistant", "content": db_message.content}
                    )
                continue

            # ── User / system / platform messages ─────────────────────────
            attachments = db_message.attachments or []

            if hydrate_images and attachments and db is not None:
                # LLM path: resolve file_ids → base64 content array
                content = self._hydrate_attachments(
                    db,
                    db_message.content,
                    attachments,
                    user_id=user_id,
                    strict_images=strict_images,
                    **(
                        {"image_byte_limits": image_byte_limits}
                        if strict_images
                        else {}
                    ),
                )
                formatted_messages.append({"role": role, "content": content})

            elif include_attachments and attachments:
                # Cache path: keep plain text + preserve attachment metadata
                # so the mixin can hydrate just-in-time before LLM dispatch
                formatted_messages.append(
                    {
                        "role": role,
                        "content": db_message.content,
                        "attachments": attachments,  # ← lean file_id refs only
                    }
                )

            else:
                # Plain text — no attachments or not needed
                formatted_messages.append({"role": role, "content": db_message.content})

        if with_reasoning:
            for db_message, formatted in zip(messages, formatted_messages):
                kept = reply_reasoning.reasoning_of(
                    db_message.role, db_message.run_id, db_message.meta_data
                )
                if kept:
                    formatted[reply_reasoning.KEY] = kept

        return formatted_messages

    # ──────────────────────────────────────────────────────────────────────────
    #  Internal / trusted-caller variants  (NO ownership check)
    # ──────────────────────────────────────────────────────────────────────────

    def create_message_internal(
        self,
        message: validator.MessageCreate,
    ) -> validator.MessageRead:
        """FOR INTERNAL/TRUSTED CALLERS ONLY."""
        logger.info(
            f"[INTERNAL] Creating message for thread_id={message.thread_id}, role={message.role}."
        )
        with SessionLocal() as db:
            db_thread = db.query(Thread).filter(Thread.id == message.thread_id).first()
            if not db_thread:
                raise HTTPException(status_code=404, detail="Thread not found")

            db_message = Message(
                id=UtilsInterface.IdentifierService.generate_message_id(),
                assistant_id=message.assistant_id,
                attachments=message.attachments or [],
                completed_at=None,
                content=message.content,
                created_at=int(time.time()),
                incomplete_at=None,
                incomplete_details=None,
                meta_data=message.meta_data or {},
                object="message",
                role=message.role,
                run_id=None,
                status=None,
                thread_id=message.thread_id,
                sender_id=message.sender_id,
                tool_id=getattr(message, "tool_id", None),
                tool_call_id=getattr(message, "tool_call_id", None),
            )
            try:
                db.add(db_message)
                db.commit()
                db.refresh(db_message)
            except Exception as e:
                db.rollback()
                logger.error(f"[INTERNAL] Error saving message: {e}")
                raise HTTPException(status_code=500, detail="Failed to create message")

            return validator.MessageRead.model_validate(
                self._prepare_for_read(db_message)
            )

    def get_raw_messages_internal(
        self,
        thread_id: str,
    ) -> List[Dict[str, Any]]:
        """
        Return lean formatted messages — plain text content with attachment
        metadata (file_id refs) preserved as a sibling key.

        FOR CACHE USE ONLY — MessageCache cold-load path.

        Output shape for messages with images:
            {"role": "user", "content": "...", "attachments": [{"type": "image", "file_id": "..."}]}

        Output shape for plain messages:
            {"role": "user", "content": "..."}

        Redis stores these lean dicts. The mixin hydrates images just before
        LLM dispatch — base64 bytes are never written to Redis.
        """
        with SessionLocal() as db:
            db_thread = db.query(Thread).filter(Thread.id == thread_id).first()
            if not db_thread:
                raise HTTPException(status_code=404, detail="Thread not found")

            messages = (
                db.query(Message)
                .filter(Message.thread_id == thread_id)
                .order_by(Message.sequence_no.asc())
                .all()
            )

            return self._format_messages_from_db(
                messages,
                hydrate_images=False,
                include_attachments=True,  # ← preserve file_id refs for mixin
                with_reasoning=True,
            )

    def get_formatted_messages_internal(
        self,
        thread_id: str,
        *,
        strict_images: bool = False,
        expected_owner_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Return fully hydrated messages — image attachments resolved to base64.

        FOR LLM CONSUMPTION ONLY — NativeExecutionService / orchestrator.
        DO NOT use this to populate Redis.
        """
        with SessionLocal() as db:
            db_thread = db.query(Thread).filter(Thread.id == thread_id).first()
            if not db_thread or (
                expected_owner_id is not None
                and db_thread.owner_id != expected_owner_id
            ):
                raise HTTPException(status_code=404, detail="Thread not found")

            messages = (
                db.query(Message)
                .filter(Message.thread_id == thread_id)
                .order_by(Message.sequence_no.asc())
                .all()
            )

            return self._format_messages_from_db(
                messages,
                hydrate_images=True,
                include_attachments=False,
                db=db,
                user_id=db_thread.owner_id,
                strict_images=strict_images,
                with_reasoning=True,
            )

    def get_identified_messages_internal(
        self,
        thread_id: str,
        *,
        strict_images: bool = False,
        expected_owner_id: Optional[str] = None,
        run_id: Optional[str] = None,
    ) -> List[
        Tuple[
            str,
            str,
            Dict[str, Any],
            bool,
            "Optional[Turn]",
            Dict[str, Any],
        ]
    ]:
        """``get_formatted_messages_internal`` with each message's id and role beside it.

        FOR THE CONDENSATION OF CODING RUNS ONLY (spec 016 phase 3): a boundary and a summary
        are named by message id. System messages are left out, as the context builder leaves
        them out; what the model is sent for a message is what the LLM path builds, and a
        turn's calls carry the words that the model wrote beside them (INV-COD-35).
        The fourth value says whether the message is one of the owner's messages that a Run
        took in while it worked (steering, spec 016 T079), which is never the Run's request. The
        fifth is the turn of the Run ``run_id`` that made the message's calls (INV-COD-38,
        INV-COD-39), None for every other message. The sixth is what the engine kept with a tool
        result, by its metadata key: what the repository tells agents (INV-COD-48), its skills
        (INV-COD-52) and the task list that the call wrote (INV-COD-53).
        """
        from src.api.entities_api.services import (
            coding_guide,
            coding_skills,
            coding_tasks,
        )
        from src.api.entities_api.services.coding_condensation import note_of, turn_of
        from src.api.entities_api.services.coding_steering import is_steering
        from src.api.entities_api.services.generated_artifact_history import (
            is_artifact_recovery_message,
        )

        def with_note(message: Message, payload: Dict[str, Any]) -> Dict[str, Any]:
            note = note_of(message.role, message.run_id, message.meta_data)
            return (
                {**payload, "content": note}
                if note and payload.get("tool_calls")
                else payload
            )

        def kept_with(message: Message) -> Dict[str, Any]:
            found = {
                module.METADATA_KEY: module.stored(
                    message.role, message.sender_id, message.meta_data
                )
                for module in (coding_guide, coding_skills, coding_tasks)
            }
            return {key: value for key, value in found.items() if value is not None}

        with SessionLocal() as db:
            db_thread = db.query(Thread).filter(Thread.id == thread_id).first()
            if not db_thread or (
                expected_owner_id is not None
                and db_thread.owner_id != expected_owner_id
            ):
                raise HTTPException(status_code=404, detail="Thread not found")

            messages = [
                m
                for m in (
                    db.query(Message)
                    .filter(Message.thread_id == thread_id)
                    .order_by(Message.sequence_no.asc())
                    .all()
                )
                if m.role != "system" and not is_artifact_recovery_message(m)
            ]
            formatted = self._format_messages_from_db(
                messages,
                hydrate_images=True,
                include_attachments=False,
                db=db,
                user_id=db_thread.owner_id,
                strict_images=strict_images,
                with_reasoning=True,
            )
            return [
                (
                    message.id,
                    message.role,
                    with_note(message, payload),
                    is_steering(message.role, message.run_id, message.meta_data),
                    (
                        turn_of(message.role, message.run_id, message.meta_data)
                        if message.run_id == run_id
                        else None
                    ),
                    kept_with(message),
                )
                for message, payload in zip(messages, formatted)
            ]

    def submit_tool_output_internal(
        self,
        message: validator.MessageCreate,
        *,
        run_id: Optional[str] = None,
        harness_epoch_id: Optional[str] = None,
    ) -> validator.MessageRead:
        """FOR INTERNAL/TRUSTED CALLERS ONLY.

        ``run_id`` is the Run whose call this is the output of; it is recorded on the message,
        so that an erasure finds what a Run wrote (INV-IAM-16). ``harness_epoch_id`` is the
        attempt of the Agent Mode Run ``run_id`` that the writer executes under: once a newer
        attempt exists the write is refused with ``HarnessFenced`` (INV-HRN-08).
        """
        with SessionLocal() as db:
            db_thread = db.query(Thread).filter(Thread.id == message.thread_id).first()
            if not db_thread:
                raise HTTPException(status_code=404, detail="Thread not found")

            db_message = Message(
                id=UtilsInterface.IdentifierService.generate_message_id(),
                assistant_id=message.assistant_id,
                content=message.content,
                created_at=int(time.time()),
                meta_data=message.meta_data or {},
                object="message",
                role="tool",
                run_id=run_id,
                thread_id=message.thread_id,
                tool_id=message.tool_id,
                tool_call_id=message.tool_call_id,
            )
            try:
                db.add(db_message)
                harness_hooks.assert_current(db, run_id, harness_epoch_id)
                db.commit()
                db.refresh(db_message)
            except HarnessFenced:
                db.rollback()
                raise
            except Exception:
                db.rollback()
                raise HTTPException(status_code=500, detail="Failed to create message")

            return validator.MessageRead.model_validate(
                self._prepare_for_read(db_message)
            )

    # ──────────────────────────────────────────────────────────────────────────
    #  Public API  (ownership enforced)
    # ──────────────────────────────────────────────────────────────────────────

    @staticmethod
    def _assert_may_name_assistant(
        db: Any, assistant_id: Optional[str], user_id: str, is_protected_key: bool
    ) -> None:
        """The Assistant that a message names must be one the caller may use.

        A message over HTTP is written into the caller's own thread, but the Assistant it names
        is another resource, so it is held to the rule of a Run's Assistant
        (services/assistant_access.py) and an id that is not the caller's to use answers like an
        id that does not exist (INV-AUT-15, INV-IAM-08).
        """
        assistant = db.get(Assistant, assistant_id) if assistant_id else None
        if assistant is None:
            raise HTTPException(status_code=404, detail="Assistant not found")
        assert_assistant_access(assistant, user_id, is_protected_key=is_protected_key)

    @staticmethod
    def _reject_parts(content: Any) -> None:
        """The column holds text: a list of parts is refused, not a failed write (INV-CNV-13)."""
        if not isinstance(content, str):
            raise HTTPException(
                status_code=422,
                detail="content must be a string; send files as attachments",
            )

    @staticmethod
    def _reject_unstorable(message: validator.MessageCreate) -> None:
        """What a client's message brings that its columns cannot hold (INV-ARC-13)."""
        kept = ("content", "tool_id", "tool_call_id", "attachments", "meta_data")
        refuse_unstorable(Message, {field: getattr(message, field) for field in kept})

    @staticmethod
    def _reject_reserved_metadata(message: validator.MessageCreate) -> None:
        if "web_media" in (message.meta_data or {}):
            raise HTTPException(status_code=422, detail="Reserved web_media metadata")
        if "generated_artifact_recovery" in (message.meta_data or {}):
            raise HTTPException(
                status_code=422, detail="Reserved generated_artifact_recovery metadata"
            )
        # A coding Run's summaries carry this key (spec 016 phase 3); only the engine writes
        # it, and what makes a summary trusted is the ledger's event, never the key.
        if "condensation" in (message.meta_data or {}):
            raise HTTPException(
                status_code=422, detail="Reserved condensation metadata"
            )
        # What a repository tells agents (spec 016, INV-COD-48): the engine alone keeps it, with
        # the result of the call that brought it.
        if "coding_guide" in (message.meta_data or {}):
            raise HTTPException(
                status_code=422, detail="Reserved coding_guide metadata"
            )
        # The repository's skills and a Run's task list (INV-COD-52, INV-COD-53): the engine
        # alone keeps them, with the results of the calls that brought or wrote them.
        for key in ("coding_skills", "coding_tasks"):
            if key in (message.meta_data or {}):
                raise HTTPException(status_code=422, detail=f"Reserved {key} metadata")
        # Where a text from outside a coding Run's session stands in its message (INV-COD-49): from
        # it Core reads which addresses that Run may open, so a client that could write it could
        # name one.
        if "coding_outside" in (message.meta_data or {}):
            raise HTTPException(
                status_code=422, detail="Reserved coding_outside metadata"
            )

    def create_message(
        self,
        message: validator.MessageCreate,
        user_id: str,
        *,
        is_protected_key: bool = False,
    ) -> validator.MessageRead:
        logger.info(
            f"Creating message for thread_id={message.thread_id}, role={message.role}."
        )
        with SessionLocal() as db:
            fence_write(db, user_id)
            self._assert_thread_owner(db, message.thread_id, user_id)
            self._reject_parts(message.content)
            self._reject_unstorable(message)
            self._assert_may_name_assistant(
                db, message.assistant_id, user_id, is_protected_key
            )
            self._reject_reserved_metadata(message)
            self._assert_attachment_owners(
                db,
                message.attachments or [],
                user_id,
            )

            db_message = Message(
                id=UtilsInterface.IdentifierService.generate_message_id(),
                assistant_id=message.assistant_id,
                attachments=message.attachments or [],
                completed_at=None,
                content=message.content,
                created_at=int(time.time()),
                incomplete_at=None,
                incomplete_details=None,
                meta_data=message.meta_data or {},
                object="message",
                role=message.role,
                run_id=None,
                status=None,
                thread_id=message.thread_id,
                # The author is the authenticated caller, never a field of the body:
                # erasure deletes messages by sender_id.
                sender_id=user_id,
                tool_id=getattr(message, "tool_id", None),
                tool_call_id=getattr(message, "tool_call_id", None),
            )
            try:
                db.add(db_message)
                db.commit()
                db.refresh(db_message)
            except Exception as e:
                db.rollback()
                logger.error(f"Error saving message: {e}")
                raise HTTPException(status_code=500, detail="Failed to create message")

            return validator.MessageRead.model_validate(
                self._prepare_for_read(db_message)
            )

    def retrieve_message(self, message_id: str, user_id: str) -> validator.MessageRead:
        with SessionLocal() as db:
            db_message = self._assert_message_owner(db, message_id, user_id)
            return self._project_message_reads(
                db, [db_message], db_message.thread_id, user_id
            )[0]

    def list_messages(
        self,
        thread_id: str,
        user_id: str,
        limit: int = 20,
        order: str = "asc",
        after: Optional[str] = None,
    ) -> validator.MessagesList:
        """One page of a thread's messages; ``after`` names the last one of the page before."""
        with SessionLocal() as db:
            self._assert_thread_owner(db, thread_id, user_id)
            query = db.query(Message).filter(Message.thread_id == thread_id)
            if after is not None:
                cursor = (
                    db.query(Message.sequence_no)
                    .filter(Message.id == after, Message.thread_id == thread_id)
                    .first()
                )
                if cursor is None:
                    raise HTTPException(status_code=404, detail="Message not found")
                query = query.filter(
                    Message.sequence_no > cursor.sequence_no
                    if order == "asc"
                    else Message.sequence_no < cursor.sequence_no
                )
            query = (
                query.order_by(Message.sequence_no.asc())
                if order == "asc"
                else query.order_by(Message.sequence_no.desc())
            )
            db_messages = query.limit(limit + 1).all()
            has_more = len(db_messages) > limit
            db_messages = db_messages[:limit]
            messages = self._project_message_reads(db, db_messages, thread_id, user_id)
            return validator.MessagesList(
                data=messages,
                first_id=messages[0].id if messages else None,
                last_id=messages[-1].id if messages else None,
                has_more=has_more,
            )

    def _resolve_reply_media(
        self, db: Any, thread_id: str, assistant_id: str, run_id: str, content: str
    ) -> Dict[str, Any]:
        ids = selected_media_ids(content)
        if not ids:
            return {}
        run = db.get(Run, run_id)
        thread = db.get(Thread, thread_id)
        if (
            run is None
            or thread is None
            or run.thread_id != thread_id
            or run.assistant_id != assistant_id
            or run.user_id != thread.owner_id
            or str(getattr(run.status, "value", run.status)) != "in_progress"
        ):
            return {}
        messages = (
            db.query(Message)
            .filter(
                Message.thread_id == thread_id,
                Message.assistant_id == assistant_id,
                Message.role == "tool",
            )
            .order_by(Message.sequence_no.desc())
            .yield_per(100)
        )
        from src.api.entities_api.services.actions_service import ActionService

        actions = ActionService()

        def lookup_action(action_id):
            try:
                return actions.get_action(action_id)
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
                return None

        results = resolve_media_records(
            ids,
            messages,
            run_id=run_id,
            thread_id=thread_id,
            assistant_id=assistant_id,
            lookup_action=lookup_action,
        )
        return {"web_media": {"run_id": run_id, "results": results}} if results else {}

    def save_assistant_message_chunk(
        self,
        thread_id: str,
        content: str,
        role: str,
        assistant_id: str,
        sender_id: str,
        is_last_chunk: bool = False,
        *,
        user_id: Optional[str] = None,
        is_protected_key: bool = False,
        web_media_run_id: Optional[str] = None,
        run_id: Optional[str] = None,
        harness_epoch_id: Optional[str] = None,
        bind_generated_artifacts: bool = False,
        note: Optional[Dict[str, Any]] = None,
        reasoning: Optional[str] = None,
        client: Optional[validator.MessageCreate] = None,
    ) -> Optional[validator.MessageRead]:
        """``client``: the body of a request over HTTP (with ``user_id``). Its metadata,
        attachments and tool call fields are stored, under the checks of a user's message
        (INV-CNV-13).

        ``note``: what a coding Run's model wrote beside the calls that ``content`` holds, and
        which turn of the Run it was (INV-COD-35, INV-COD-38, ``coding_condensation.turn_note``);
        kept in the message's metadata, which only the engine can reach here.

        ``reasoning``: what the reply's provider wants back with the thread; kept in the same
        place (``reply_reasoning``).

        What the engine saves (no ``user_id``) is a reply that a model was paid for. After a fault
        of the database that passes it is written again, at most twice, under the same id, so that
        a write of which only the answer was lost is not made a second time (INV-CNV-11). A caller
        over HTTP is told at once.
        """
        if bind_generated_artifacts and (
            not run_id or user_id is not None or role != "assistant"
        ):
            raise ValueError(
                "Generated artifact binding is internal assistant output only"
            )
        if (note or reasoning) and (
            not run_id or user_id is not None or role != "assistant"
        ):
            raise ValueError(
                "A turn's note and its reasoning are internal assistant output only"
            )
        if client is not None and user_id is None:
            raise ValueError("A request's fields come with its caller")
        reply = {
            "id": UtilsInterface.IdentifierService.generate_message_id(),
            "text": None,  # taken from the chunks once
        }
        for wait in (*(() if user_id is not None else _SAVE_WAITS), None):
            try:
                return self._write_reply(
                    reply,
                    wait is not None,
                    thread_id,
                    content,
                    role,
                    assistant_id,
                    sender_id,
                    is_last_chunk,
                    user_id=user_id,
                    is_protected_key=is_protected_key,
                    web_media_run_id=web_media_run_id,
                    run_id=run_id,
                    harness_epoch_id=harness_epoch_id,
                    bind_generated_artifacts=bind_generated_artifacts,
                    note=note,
                    reasoning=reasoning,
                    client=client,
                )
            except DBAPIError as exc:
                if wait is None or not _passes(exc):
                    raise
                logger.warning("A reply could not be written; trying again")
                time.sleep(wait)

    def _write_reply(
        self,
        reply: Dict[str, Any],
        again: bool,
        thread_id: str,
        content: str,
        role: str,
        assistant_id: str,
        sender_id: str,
        is_last_chunk: bool,
        *,
        user_id: Optional[str],
        is_protected_key: bool,
        web_media_run_id: Optional[str],
        run_id: Optional[str],
        harness_epoch_id: Optional[str],
        bind_generated_artifacts: bool,
        note: Optional[Dict[str, Any]],
        reasoning: Optional[str],
        client: Optional[validator.MessageCreate],
    ) -> Optional[validator.MessageRead]:
        """One try of ``save_assistant_message_chunk``. ``again``: another try follows a fault
        that passes, so the fault is left to the caller."""
        with SessionLocal() as db:
            # The engine's own write ends work admitted before a quarantine and takes no
            # fence; a request's does.
            if user_id is not None:
                fence_write(db, user_id)
                self._assert_thread_owner(db, thread_id, user_id)
                self._assert_may_name_assistant(
                    db, assistant_id, user_id, is_protected_key
                )
                # Over HTTP the author is the authenticated caller, whatever the body
                # names; only the run engine (no user_id) records an assistant as sender.
                sender_id = user_id
                self._reject_parts(content)
                if client is not None:
                    self._reject_unstorable(client)
                    self._reject_reserved_metadata(client)
                    self._assert_attachment_owners(
                        db, client.attachments or [], user_id
                    )

            if run_id is not None:
                if user_id is not None or role != "assistant":
                    raise ValueError(
                        "Run correlation is internal assistant output only"
                    )
                run = db.get(Run, run_id)
                thread = db.get(Thread, thread_id)
                if (
                    run is None
                    or thread is None
                    or not run.user_id
                    or run.thread_id != thread_id
                    or run.assistant_id != assistant_id
                    or run.user_id != thread.owner_id
                ):
                    raise ValueError("Assistant output does not match its Run")
                if web_media_run_id is not None and web_media_run_id != run_id:
                    raise ValueError(
                        "Web media Run does not match assistant output Run"
                    )

            if reply["text"] is None:
                # Keep concurrent internal Runs from sharing a thread-only buffer.
                buffer_key = (thread_id, run_id) if run_id is not None else thread_id
                self.message_chunks.setdefault(buffer_key, []).append(content)

                if not is_last_chunk:
                    return None

                reply["text"] = "".join(self.message_chunks.pop(buffer_key, []))
            elif (stored := db.get(Message, reply["id"])) is not None:
                # The write before had arrived; only its answer was lost.
                return validator.MessageRead.model_validate(
                    self._prepare_for_read(stored)
                )
            complete_message = reply["text"]
            metadata = {}
            if web_media_run_id is not None:
                if user_id is not None or role != "assistant":
                    raise ValueError(
                        "Web media selection is internal assistant output only"
                    )
                metadata = self._resolve_reply_media(
                    db, thread_id, assistant_id, web_media_run_id, complete_message
                )
            if note:
                from src.api.entities_api.services.coding_condensation import NOTE_KEY

                metadata = {**metadata, NOTE_KEY: note}
            if reasoning:
                metadata = {**metadata, reply_reasoning.KEY: reasoning}
            if client is not None:
                metadata = {**(client.meta_data or {}), **metadata}
            db_message = Message(
                id=reply["id"],
                assistant_id=assistant_id,
                attachments=(client.attachments or []) if client else [],
                tool_id=client.tool_id if client else None,
                tool_call_id=client.tool_call_id if client else None,
                completed_at=int(time.time()),
                content=complete_message,
                created_at=int(time.time()),
                meta_data=metadata,
                object="message",
                role=role,
                run_id=run_id,
                thread_id=thread_id,
                sender_id=sender_id,
            )
            try:
                if bind_generated_artifacts:
                    from src.api.entities_api.services.generated_artifact_history import (
                        bind_pending_generated_artifacts,
                    )

                    bind_pending_generated_artifacts(db, db_message)
                else:
                    db.add(db_message)
                # Last, because the check takes the attempt's lock too (Run, then attempt).
                harness_hooks.assert_current(db, run_id, harness_epoch_id)
                db.commit()
                db.refresh(db_message)
            except HarnessFenced:
                db.rollback()
                raise
            except Exception as exc:
                db.rollback()
                if again and _passes(exc):
                    raise
                raise HTTPException(status_code=500, detail="Failed to save message")

            return validator.MessageRead.model_validate(
                self._prepare_for_read(db_message)
            )

    def get_formatted_messages(
        self,
        thread_id: str,
        user_id: str,
        limit: int = FORMATTED_PAGE_MAX,
    ) -> List[Dict[str, Any]]:
        """Public API — ownership enforced. Hydrates images for LLM consumption.

        The newest ``limit`` messages, oldest first; the message list pages the older ones.
        """
        with SessionLocal() as db:
            self._assert_thread_owner(db, thread_id, user_id)
            newest = (
                db.query(Message)
                .filter(Message.thread_id == thread_id)
                .order_by(Message.sequence_no.desc())
                .limit(limit + 1)
                .all()
            )
            messages = newest[:limit][::-1]
            if len(newest) > limit:
                # A model refuses a tool result whose call is not there.
                while messages and messages[0].role == "tool":
                    messages.pop(0)
            return self._format_messages_from_db(
                messages,
                hydrate_images=True,
                include_attachments=False,
                db=db,
                user_id=user_id,
            )

    def submit_tool_output(
        self,
        message: validator.MessageCreate,
        user_id: str,
        *,
        is_protected_key: bool = False,
    ) -> Tuple[validator.MessageRead, bool]:
        """Store what a client's tool answered: the message, and whether it is new.

        A call keeps its first answer (INV-RUN-23). The same one again gets the stored message
        back, as when the client never saw the reply to its first request; another one gets 409.
        """
        from src.api.entities_api.services.actions_service import (
            TEXT_ANSWERED,
            answer_to,
        )

        with SessionLocal() as db:
            # One answer of an owner after the other: the fence locks the owner's row.
            fence_write(db, user_id)
            self._assert_thread_owner(db, message.thread_id, user_id)
            self._refuse_an_answer_to_what_core_runs(db, message)
            self._reject_parts(message.content)
            self._reject_unstorable(message)
            self._assert_may_name_assistant(
                db, message.assistant_id, user_id, is_protected_key
            )
            self._reject_reserved_metadata(message)
            call = self._answered_call(db, message)
            answer = answer_to(db, call) if call else None
            if answer is not None:
                if answer.content != message.content:
                    raise HTTPException(status_code=409, detail=TEXT_ANSWERED)
                return (
                    validator.MessageRead.model_validate(
                        self._prepare_for_read(answer)
                    ),
                    False,
                )
            db_message = Message(
                id=UtilsInterface.IdentifierService.generate_message_id(),
                assistant_id=message.assistant_id,
                content=message.content,
                created_at=int(time.time()),
                meta_data=message.meta_data or {},
                object="message",
                role="tool",
                # Like every message that arrives over HTTP, a tool output is attributed
                # to the authenticated caller, never to a body field.
                sender_id=user_id,
                thread_id=message.thread_id,
                # Both names of the call, whichever the client gave.
                tool_id=call.id if call else message.tool_id,
                tool_call_id=message.tool_call_id or (call and call.tool_call_id),
            )
            try:
                db.add(db_message)
                db.commit()
                db.refresh(db_message)
            except Exception:
                db.rollback()
                raise HTTPException(status_code=500, detail="Failed to create message")

            return (
                validator.MessageRead.model_validate(
                    self._prepare_for_read(db_message)
                ),
                True,
            )

    @staticmethod
    def _answered_call(db: Any, message: validator.MessageCreate) -> Optional[Action]:
        """The call of a Run of the thread that a tool output names: by the Action's id, else
        the newest with the id that its model gave it, since models use these ids again.
        """
        calls = (
            db.query(Action)
            .join(Run, Action.run_id == Run.id)
            .filter(Run.thread_id == message.thread_id)
        )
        call = None
        if message.tool_id:
            call = calls.filter(Action.id == message.tool_id).first()
        if call is None and message.tool_call_id:
            call = (
                calls.filter(Action.tool_call_id == message.tool_call_id)
                .order_by(Action.triggered_at.desc())
                .first()
            )
        return call

    @staticmethod
    def _refuse_an_answer_to_what_core_runs(
        db: Any, message: validator.MessageCreate
    ) -> None:
        """A tool output over HTTP never answers a call that Core runs itself (FR-021)."""
        from src.api.entities_api.services.actions_service import (
            TEXT_CORE_RUNS_IT,
            core_runs,
        )

        named = [Action.id == message.tool_id] if message.tool_id else []
        if message.tool_call_id:
            named.append(Action.tool_call_id == message.tool_call_id)
        if not named:
            return
        running = (
            db.query(Action)
            .join(Run, Action.run_id == Run.id)
            .filter(
                Run.thread_id == message.thread_id,
                Action.status == "processing",
                or_(*named),
            )
        )
        if any(core_runs(db, action) for action in running.all()):
            raise HTTPException(status_code=409, detail=TEXT_CORE_RUNS_IT)

    def delete_message(self, message_id: str, user_id: str) -> validator.MessageDeleted:
        from src.api.entities_api.cache import message_cache

        with SessionLocal() as db:
            fence_write(db, user_id)
            db_msg = self._assert_message_owner(db, message_id, user_id)
            # The model is sent the thread's copy in Redis, which every later message keeps
            # alive: it goes before the row does, so that once this answers no Run is sent
            # the deleted text (INV-CNV-10). Without Redis nothing is deleted.
            try:
                message_cache.get_sync_message_cache().forget_deleted_sync(
                    db_msg.thread_id
                )
            except Exception:
                logger.warning(
                    "The cached history of a thread could not be dropped; "
                    "nothing was deleted."
                )
                raise HTTPException(
                    status_code=503,
                    detail="The message could not be deleted now; retry later.",
                )
            db.delete(db_msg)
            db.commit()
            return validator.MessageDeleted(id=message_id)


# ──────────────────────────────────────────────────────────────────────────────
#  Module-level helper
# ──────────────────────────────────────────────────────────────────────────────


def _detect_mime_from_b64(b64_string: str) -> str:
    """Validate base64 syntax and identify supported image signatures.

    This is not a full image decoder. Managed dispatch must additionally validate
    the image structure and resource limits before contacting the provider.
    """
    import base64 as _base64
    import binascii

    if not isinstance(b64_string, str) or not b64_string:
        raise ValueError("Invalid image data")
    try:
        raw = _base64.b64decode(b64_string, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("Invalid image data") from None
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    if raw[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    raise ValueError("Unsupported image data")
