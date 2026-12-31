import logging

# src/api/entities_api/services/actions_service.py
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from projectdavid_common import UtilsInterface, ValidationInterface
from projectdavid_orm.projectdavid_orm.models import AssistantMcpTool
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.db.isolation import read_committed
from src.api.entities_api.harness import hooks as harness_hooks
from src.api.entities_api.harness import vocabulary as harness_vocabulary
from src.api.entities_api.harness.errors import HarnessError
from src.api.entities_api.models.models import Action, Message, Run
from src.api.entities_api.services import coding_explore, coding_outside
from src.api.entities_api.services.run_claim import ENDED_STATUSES
from src.api.entities_api.services.run_metadata_policy import (
    reject_deleted_conversation,
)
from src.api.entities_api.services.storable_values import refuse_unstorable
from src.api.entities_api.utilities.conversion_utils import datetime_to_iso
from src.api.entities_api.utilities.safe_errors import internal_error

validator = ValidationInterface()
logger = logging.getLogger(__name__)

# A coding call's Action (spec 016) is the engine's to write, and its owner decides a call that
# waits through its own route (approve mode, INV-COD-27): a client never answers one, never
# writes one and is never handed one to run.
TEXT_CODING_CALL = (
    "A coding call's Action is written only by the engine that runs it; decide a call "
    "that waits with POST /v1/actions/{action_id}/decision."
)
# A call of a tool of an MCP server is Core's to run (spec 005 FR-021).
TEXT_CORE_RUNS_IT = "Core runs this tool call; its result comes from Core."
# A call keeps its first answer (INV-RUN-23): the program that comes second is told so.
TEXT_ANSWERED = "This tool call already has an answer; the first one counts."


def core_runs(db, action: Action) -> bool:
    """Whether Core runs ``action`` at this moment: a call of a tool of an MCP server that the
    Run's Assistant has attached, which the engine marks as processing, of a Run that goes on.
    """
    run = action.run
    if run is None or action.status != "processing":
        return False
    if getattr(run.status, "value", run.status) in ENDED_STATUSES:
        return False
    attached = db.query(AssistantMcpTool.id).filter(
        AssistantMcpTool.assistant_id == run.assistant_id,
        AssistantMcpTool.provider_name == action.tool_name,
        AssistantMcpTool.enabled.is_(True),
    )
    return attached.first() is not None


def _is_engine_call(action: Action, run: Any) -> bool:
    """Whether ``action`` is a call of ``invoke_skill`` or ``task_tracker`` that the engine made
    for a coding Run (INV-COD-52, INV-COD-53): never a client's to write or to run."""
    return (
        harness_vocabulary.engine_operation(
            action.tool_name, getattr(run, "tools", None), action.function_args
        )
        is not None
    )


def answer_to(db, action: Action) -> Optional[Message]:
    """The answer to a call that the thread of its Run holds."""
    return (
        db.query(Message)
        .join(Run, Run.thread_id == Message.thread_id)
        .filter(
            Run.id == action.run_id,
            Message.role == "tool",
            Message.tool_id == action.id,
        )
        .order_by(Message.sequence_no)
        .first()
    )


def _repeats_the_end(db, action: Action, update: Any) -> bool:
    """Whether an owner's write says again how a call ended, so that nothing has to change.

    A write that would take the end back is refused with 409: another state or another result of
    a call that ended, and a claim of one that has its answer (INV-RUN-23). A call that was given
    up before it had an answer can be claimed again.
    """
    db.refresh(action, with_for_update=True)
    now, asked = action.status, update.status.value
    if now != "completed" and answer_to(db, action) is None:
        return False
    if now in ("completed", "failed"):
        kept, brought = action.result, update.result
        if asked == now and (brought is None or brought == kept):
            return True
        refused = asked != now or kept is not None
    else:
        refused = asked not in ("completed", "failed")
    if refused:
        raise HTTPException(status_code=409, detail=TEXT_ANSWERED)
    return False


class ActionService:
    def __init__(self):
        logger.info("ActionService initialized.")

    @staticmethod
    def _assert_run_owner(db, run_id: str, user_id: str) -> None:
        run = db.query(Run).filter(Run.id == run_id, Run.user_id == user_id).first()
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")

    @staticmethod
    def _refuse_after_its_conversation(db, run_id: str) -> None:
        """A client puts nothing more into a Run whose conversation was deleted (INV-RUN-24). The
        Run's row stays locked, as when it is emptied, so nothing comes in while that goes on.
        """
        run = db.query(Run).filter(Run.id == run_id).populate_existing()
        reject_deleted_conversation(run.with_for_update().one())

    @staticmethod
    def _refuse_an_owners_coding_call(action: Action, user_id: Optional[str]) -> None:
        """An owner's write through the API (``user_id`` given) never reaches a coding call,
        a coding Run's call outside its session (INV-COD-50), nor an explore call of a Run that
        declares explorers (tasks T081)."""
        if user_id is not None and (
            action.tool_name in harness_vocabulary.CODING_TOOL_NAMES
            or coding_outside.is_outside_call(action, action.run)
            or _is_engine_call(action, action.run)
        ):
            raise HTTPException(status_code=409, detail=TEXT_CODING_CALL)
        if user_id is not None and coding_explore.is_explore_call(action, action.run):
            raise HTTPException(status_code=409, detail=coding_explore.TEXT_ENGINE_ONLY)

    @staticmethod
    def _refuse_a_write_of_what_core_runs(
        db, action: Action, user_id: Optional[str]
    ) -> None:
        if user_id is not None and core_runs(db, action):
            raise HTTPException(status_code=409, detail=TEXT_CORE_RUNS_IT)

    @staticmethod
    def _get_action_or_404(db, action_id: str, user_id: Optional[str] = None) -> Action:
        query = db.query(Action).filter(Action.id == action_id)
        if user_id is not None:
            query = query.join(Run, Action.run_id == Run.id).filter(
                Run.user_id == user_id
            )
        action = query.first()
        if action is None:
            raise HTTPException(status_code=404, detail="Action not found")
        return action

    @staticmethod
    def _normalize_confidence(payload: Optional[Dict[str, Any]]) -> Optional[float]:
        """
        Extracts and sanitizes confidence score from decision payload.
        Handles: 0.95, 95, "0.95", "95%", None.
        Returns a float between 0.0 and 1.0.
        """
        if not payload:
            return None

        raw = payload.get("confidence")
        if raw is None:
            return None

        try:
            # Convert string to float if necessary (stripping % if present)
            if isinstance(raw, str):
                raw = float(raw.replace("%", "").strip())

            val = float(raw)

            # Heuristic: If > 1.0, assume it's a percentage (e.g. 95 -> 0.95)
            if val > 1.0:
                val = val / 100.0

            # Clamp to 0.0 - 1.0 range just to be safe
            return max(0.0, min(1.0, val))

        except (ValueError, TypeError):
            # Log this mismatch if needed, but return None or 0.0 to prevent crashing
            return 0.0

    def update_action_stream_state(self, action_id: str, state: dict):
        with SessionLocal() as db:
            action = db.query(Action).get(action_id)
            if not action:
                raise HTTPException(status_code=404, detail="Action not found")

            if action.meta_data is None:
                action.meta_data = {}

            current_meta = dict(action.meta_data) if action.meta_data else {}
            current_meta["stream_state"] = {
                "buffer": state.get("buffer", []),
                "received_lines": state.get("received_lines", 0),
                "last_update": datetime.utcnow().isoformat(),
            }
            action.meta_data = current_meta
            db.commit()

    def update_action_output(
        self, action_id: str, new_content: str, is_partial: bool = True
    ):
        with SessionLocal() as db:
            action = db.query(Action).get(action_id)
            if not action:
                raise HTTPException(status_code=404, detail="Action not found")

            if not action.result or isinstance(action.result, str):
                action.result = {
                    "full_output": "",
                    "partials": [],
                    "status": "in_progress",
                }

            current_result = dict(action.result)
            if is_partial:
                current_result["partials"].append(
                    {
                        "function_call": new_content,
                        "timestamp": datetime.utcnow().isoformat(),
                    }
                )
            else:
                current_result["full_output"] = new_content
                current_result["status"] = "completed"
                action.status = "completed"
                action.processed_at = datetime.utcnow()

            action.result = current_result
            db.commit()

    def create_action(
        self,
        action_data: validator.ActionCreate,
        *,
        user_id: Optional[str] = None,
        harness_epoch_id: Optional[str] = None,
    ) -> validator.ActionRead:
        """
        Creates a new action.
        COMPATIBILITY FIX: Now persists tool_name, decision_payload, and confidence_score.

        ``harness_epoch_id`` is the execution attempt of the engine that creates the Action
        (spec 014): the Action is refused when a newer attempt owns the Run, or when the Run has
        ended. An Action of an Agent Mode Run is recorded in the execution ledger by the same
        transaction.
        """
        logger.info(
            "Creating action for tool: %s, run_id: %s",
            action_data.tool_name,
            action_data.run_id,
        )

        with SessionLocal() as db:
            read_committed(db)
            if user_id is not None:
                self._assert_run_owner(db, action_data.run_id, user_id)
                self._refuse_after_its_conversation(db, action_data.run_id)
                kept = ("tool_name", "tool_call_id", "status", "turn_index")
                kept += ("function_args", "decision")
                refuse_unstorable(Action, {k: getattr(action_data, k) for k in kept})
            try:
                # [FIX 1] Move Logic Inside Try Block
                # If this fails (e.g. AttributeError), it will now be caught by the generic Exception handler below
                # instead of returning a raw 500.

                # [FIX 2] Correct Attribute Name
                # Changed 'action_data.decision_payload' to 'action_data.decision' to match the Pydantic model
                # field used in the Action constructor below.
                calculated_confidence = self._normalize_confidence(action_data.decision)

                new_action_id = UtilsInterface.IdentifierService.generate_action_id()
                new_action = Action(
                    id=new_action_id,
                    run_id=action_data.run_id,
                    triggered_at=datetime.now(),
                    expires_at=action_data.expires_at,
                    function_args=action_data.function_args,
                    status=action_data.status or "pending",
                    tool_call_id=action_data.tool_call_id,
                    tool_name=action_data.tool_name,
                    turn_index=action_data.turn_index or 0,
                    # --- [NEW] TELEMETRY FIELDS ---
                    decision_payload=action_data.decision,  # The full JSON (Why)
                    confidence_score=calculated_confidence,  # The Index (How sure)
                    # ------------------------------
                )

                db.add(new_action)
                harness_hooks.action_created(db, new_action, epoch_id=harness_epoch_id)
                db.commit()
                db.refresh(new_action)

                return validator.ActionRead(
                    id=new_action.id,
                    run_id=new_action.run_id,
                    tool_call_id=new_action.tool_call_id,
                    tool_name=new_action.tool_name,
                    status=new_action.status,
                    result=new_action.result,
                    triggered_at=datetime_to_iso(new_action.triggered_at),
                    turn_index=new_action.turn_index,
                )
            except IntegrityError as e:
                db.rollback()
                logger.error("IntegrityError during action creation: %s", str(e))
                raise HTTPException(status_code=400, detail="Invalid action data")
            except HarnessError:
                db.rollback()
                raise
            except Exception as e:
                db.rollback()
                raise internal_error(
                    "CreateAction",
                    e,
                    detail="Server Error during action creation.",
                ) from e

    def get_action(
        self, action_id: str, *, user_id: Optional[str] = None
    ) -> validator.ActionRead:
        """Retrieve an action by ID, scoped to its Run owner for HTTP callers."""
        with SessionLocal() as db:
            action = self._get_action_or_404(db, action_id, user_id)

            return validator.ActionRead(
                id=action.id,
                run_id=action.run_id,
                tool_name=action.tool_name,  # COMPATIBILITY FIX
                tool_call_id=action.tool_call_id,
                turn_index=action.turn_index,
                triggered_at=datetime_to_iso(action.triggered_at),
                expires_at=datetime_to_iso(action.expires_at),
                is_processed=action.is_processed,
                processed_at=datetime_to_iso(action.processed_at),
                status=action.status,
                function_args=action.function_args,
                result=action.result,
            )

    def update_action_status(
        self,
        action_id: str,
        action_update: validator.ActionUpdate,
        *,
        user_id: Optional[str] = None,
        harness_epoch_id: Optional[str] = None,
    ) -> validator.ActionRead:
        if user_id is not None:
            refuse_unstorable(Action, {"result": action_update.result})
        with SessionLocal() as db:
            read_committed(db)
            action = self._get_action_or_404(db, action_id, user_id)
            self._refuse_an_owners_coding_call(action, user_id)
            self._refuse_a_write_of_what_core_runs(db, action, user_id)
            if user_id is not None:
                self._refuse_after_its_conversation(db, action.run_id)

            harness_hooks.lock_action(db, action)
            if user_id is not None and _repeats_the_end(db, action, action_update):
                return self._updated(action)
            previous_status = action.status
            action.status = action_update.status
            action.result = action_update.result

            if action_update.status == "completed":
                action.is_processed = True
                action.processed_at = datetime.now()

            # Spec 014: a write from a superseded attempt is refused; an Action of an Agent
            # Mode Run that reaches a terminal status is recorded in the same transaction.
            harness_hooks.action_status_changed(
                db, action, previous_status, epoch_id=harness_epoch_id
            )
            db.commit()
            db.refresh(action)
            return self._updated(action)

    @staticmethod
    def _updated(action: Action) -> validator.ActionRead:
        return validator.ActionRead(
            id=action.id,
            run_id=action.run_id,
            tool_call_id=action.tool_call_id,
            tool_name=action.tool_name,  # COMPATIBILITY FIX
            status=action.status,
            result=action.result,
            processed_at=datetime_to_iso(action.processed_at),
        )

    def get_actions_by_status(
        self,
        run_id: str,
        status: Optional[str] = "pending",
        *,
        user_id: Optional[str] = None,
    ) -> List[validator.ActionRead]:
        with SessionLocal() as db:
            if user_id is not None:
                self._assert_run_owner(db, run_id, user_id)
            actions = (
                db.query(Action)
                .filter(Action.run_id == run_id, Action.status == status)
                .all()
            )
            return [
                validator.ActionRead(
                    id=action.id,
                    run_id=action.run_id,
                    tool_call_id=action.tool_call_id,
                    tool_name=action.tool_name,  # COMPATIBILITY FIX
                    triggered_at=datetime_to_iso(action.triggered_at),
                    status=action.status,
                    function_args=action.function_args,
                    result=action.result,
                )
                for action in actions
            ]

    def get_pending_actions(
        self, run_id=None, *, user_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """The calls that wait for their client: open, and without an answer."""
        with SessionLocal() as db:
            if user_id is not None:
                self._assert_run_owner(db, run_id, user_id)
            target_statuses = ["pending", "action_required", "requires_action"]

            # 1. Select Action objects
            # We use joinedload(Action.run) to efficiently fetch the related Run status in one go
            query = (
                db.query(Action)
                .options(joinedload(Action.run))
                .filter(Action.status.in_(target_statuses))
            )

            # 2. Filter by Run ID if provided
            if run_id:
                query = query.filter(Action.run_id == run_id)

            # A coding call is never a client's to run, not even one that waits for its
            # owner's decision (approve mode, INV-COD-27), nor a call outside the session
            # (INV-COD-50) or an explore call (T081). A client that hands in an answer and says
            # no more leaves its call open: it is answered all the same (INV-RUN-23).
            actions = [
                action
                for action in query.all()
                if action.tool_name not in harness_vocabulary.CODING_TOOL_NAMES
                if not coding_outside.is_outside_call(action, action.run)
                if not _is_engine_call(action, action.run)
                if not coding_explore.is_explore_call(action, action.run)
                if answer_to(db, action) is None
            ]

            # 3. Convert to Dictionary
            return [
                {
                    "action_id": action.id,
                    "tool_call_id": action.tool_call_id,
                    "action_status": action.status,
                    "function_arguments": action.function_args,  # Automatically handled since column is JSON type
                    "tool_name": action.tool_name,
                    "run_id": action.run_id,
                    # Access the relationship safely
                    "run_status": action.run.status if action.run else None,
                }
                for action in actions
            ]

    def delete_action(self, action_id: str, *, user_id: Optional[str] = None) -> None:
        with SessionLocal() as db:
            action = self._get_action_or_404(db, action_id, user_id)
            self._refuse_an_owners_coding_call(action, user_id)
            self._refuse_a_write_of_what_core_runs(db, action, user_id)
            db.delete(action)
            db.commit()
