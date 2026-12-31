# src/api/entities_api/services/runs_service.py
import json
import logging
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException
from projectdavid_common import UtilsInterface, ValidationInterface
from projectdavid_common.validation import StatusEnum
from sqlalchemy.orm import Session

from src.api.entities_api.clients.bedrock_models import (
    resolve_managed_model_id,
    to_public_model_id,
    validate_reasoning_effort,
)
from src.api.entities_api.clients.inference_accounting_context import usage_readable
from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.db.isolation import read_committed
from src.api.entities_api.harness import hooks as harness_hooks
from src.api.entities_api.models.models import Assistant, Run, Thread
from src.api.entities_api.services import coding_tool
from src.api.entities_api.services.assistant_access import assert_assistant_access
from src.api.entities_api.services.erasure_state import require_mutable_user
from src.api.entities_api.services.run_metadata_policy import (
    EXECUTION_CLAIM_KEY,
    reject_cleared_metadata,
    reject_deleted_conversation,
    reject_engine_owned_fields,
    reject_engine_owned_metadata,
)
from src.api.entities_api.services.run_settings import run_settings
from src.api.entities_api.services.storable_values import refuse_unstorable
from src.api.entities_api.services.threads_service import ThreadService
from src.api.entities_api.services.unserved_models import unserved_reason

validator = ValidationInterface()

# Fields that are safe to update mid-run via update_run_fields.
# Anything not in this set is silently ignored, preventing accidental
# corruption of structural fields like assistant_id, thread_id, object, etc.
MUTABLE_RUN_FIELDS = {
    "started_at",
    "last_error",
    "incomplete_details",
    "current_turn",
    "meta_data",
}

# The terminal clocks move with the status, so only a status transition writes them
# (INV-RUN-04). An earlier version of this route stored them, so a patch that still carries
# one is refused (422) instead of being ignored like a structural field.
TERMINAL_TIMESTAMP_FIELDS = frozenset({"completed_at", "failed_at"})

# Sentinel for valid truncation_strategy values.
# Old dev runs may have '{}' or other non-enum strings written before the
# schema was locked. Anything outside this set is coerced to None in
# _to_read_model to prevent Pydantic ValidationErrors on list endpoints.
_VALID_TRUNCATION = {"auto", "disabled"}

TERMINAL_RUN_STATUSES = (
    StatusEnum.completed,
    StatusEnum.failed,
    StatusEnum.cancelled,
    StatusEnum.expired,
)


class RunService:
    def __init__(self) -> None:
        self.logger = logging.getLogger(__name__)

    # ──────────────────────────────────────────────────────────────────
    # Helpers
    # ──────────────────────────────────────────────────────────────────

    @staticmethod
    def _to_epoch(value: Optional[Any]) -> Optional[int]:
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return int(value)
        if isinstance(value, datetime):
            return int(value.timestamp())
        try:
            return int(str(value))
        except Exception:
            return None

    @staticmethod
    def _ensure_dict(value: Any) -> Dict[str, Any]:
        """Ensures Pydantic receives a dict, preventing validation crashes."""
        if value is None:
            return {}
        if isinstance(value, dict):
            return value
        if isinstance(value, str):
            try:
                v = json.loads(value)
                return v if isinstance(v, dict) else {}
            except Exception:
                return {}
        return {}

    def _get_run_or_404(self, run_id: str, db: Session) -> Run:
        run = db.query(Run).filter(Run.id == run_id).first()
        if not run:
            raise HTTPException(status_code=404, detail="Run not found")
        return run

    def _to_read_model(self, r: Run, *, public: bool = True) -> validator.Run:
        """Standardized mapping to prevent 'missing field' errors in Pydantic.

        ``public=True`` (default) projects managed routes to canonical
        ``projectdavid/<slug>`` identifiers for customer-facing responses.
        Internal orchestration callers (``retrieve_run`` without ``user_id``)
        pass ``public=False`` so routing, delegation, and lineage checks see
        the exact internal route.
        """
        # Coerce stale/malformed truncation_strategy values from old dev runs.
        # '{}', '', or any non-enum string → None (schema accepts Optional).
        raw_truncation = r.truncation_strategy
        if raw_truncation not in _VALID_TRUNCATION:
            raw_truncation = None

        return validator.Run(
            id=r.id,
            user_id=r.user_id,
            assistant_id=r.assistant_id,
            cancelled_at=self._to_epoch(r.cancelled_at),
            completed_at=self._to_epoch(r.completed_at),
            current_turn=getattr(r, "current_turn", None),
            created_at=self._to_epoch(r.created_at),
            expires_at=self._to_epoch(r.expires_at) or 0,
            failed_at=self._to_epoch(r.failed_at),
            incomplete_details=r.incomplete_details,
            # A client older than common 0.84.1 requires a string here.
            instructions=r.instructions or "",
            last_error=r.last_error,
            max_completion_tokens=r.max_completion_tokens,
            max_prompt_tokens=r.max_prompt_tokens,
            reasoning_effort=getattr(r, "reasoning_effort", None),
            # Without the claim of the request that executes the Run, which no reader needs.
            meta_data={
                key: value
                for key, value in self._ensure_dict(r.meta_data).items()
                if key != EXECUTION_CLAIM_KEY
            },
            model=to_public_model_id(r.model or "") if public else (r.model or ""),
            object=r.object or "thread.run",
            parallel_tool_calls=bool(r.parallel_tool_calls),
            required_action=r.required_action,
            response_format=r.response_format or "text",
            started_at=self._to_epoch(r.started_at),
            status=(r.status.value if hasattr(r.status, "value") else r.status),
            thread_id=r.thread_id,
            tool_choice=r.tool_choice or "auto",
            tools=(r.tools if r.tools is not None else []),
            truncation_strategy=raw_truncation,
            # Legacy Run.usage is not authoritative. Only authenticated
            # detailed retrieval attaches an aggregate from the attempt ledger.
            usage=None,
            # A Run that records none leaves its model its own default, which the SDKs
            # write as 1.
            temperature=r.temperature if r.temperature is not None else 1.0,
            top_p=r.top_p if r.top_p is not None else 1.0,
            tool_resources=self._ensure_dict(r.tool_resources),
        )

    # ──────────────────────────────────────────────────────────────────
    # Ownership guard
    # ──────────────────────────────────────────────────────────────────

    @staticmethod
    def _assert_owner(run: Run, user_id: str) -> None:
        """
        Raise the missing-run 404 unless user_id owns this run.

        A run is never shared, so anyone else gets exactly the answer for an id
        that does not exist: a read or a change never confirms that another
        tenant's run exists (INV-IAM-08).
        Used by all user-facing endpoints.
        Internal orchestration callers use separate trusted paths.
        """
        if run.user_id != user_id:
            raise HTTPException(status_code=404, detail="Run not found")

    # ──────────────────────────────────────────────────────────────────
    # Cross-resource guard (creation time)
    # ──────────────────────────────────────────────────────────────────

    @staticmethod
    def _assert_assistant_access(
        assistant: Assistant, user_id: str, *, is_protected_key: bool = False
    ) -> None:
        """
        At run creation time, verify the caller owns or is shared on the
        assistant they are trying to run against.

        Closes the attack vector: valid user + known assistant_id they don't own
        could otherwise spin up runs against someone else's assistant and consume
        their context, tools, and quota.

        The rule is shared with every other write that names an Assistant
        (services/assistant_access.py), so there is one copy of it.
        """
        assert_assistant_access(assistant, user_id, is_protected_key=is_protected_key)

    # ──────────────────────────────────────────────────────────────────
    # CRUD
    # ──────────────────────────────────────────────────────────────────

    @staticmethod
    def _lock_thread_for_run_creation(
        db: Session,
        thread_id: str,
        user_id: str,
    ) -> None:
        # Serialize competing run creation only for this thread.
        # Different thread rows remain independently concurrent.
        thread = (
            db.query(Thread).filter(Thread.id == thread_id).with_for_update().first()
        )

        if not thread:
            raise HTTPException(
                status_code=404,
                detail="Thread not found",
            )

        # Match ThreadService's canonical owner / legacy participant guard
        # before scanning runs or creating a new run on this thread.
        ThreadService._assert_owner(thread, user_id)

        # The Thread row above is the per-thread mutex.
        #
        # Do not lock the runs query. A locking range scan can
        # block unrelated thread IDs on MySQL/InnoDB.
        active_run = (
            db.query(Run)
            .filter(
                Run.thread_id == thread_id,
                Run.status.notin_(TERMINAL_RUN_STATUSES),
            )
            .order_by(Run.created_at.desc())
            .first()
        )

        if active_run:
            raise HTTPException(
                status_code=409,
                detail=("Thread already has a " "non-terminal run."),
            )

    def create_run(
        self,
        run_data: validator.RunCreate,
        *,
        user_id: str,
        is_protected_key: bool = False,
        trusted_metadata: bool = False,
    ) -> validator.Run:
        # A client may not write the keys the engine keeps its own bookkeeping in. Only the
        # engine, creating a delegated child Run, writes them (INV-AUT-03).
        if not trusted_metadata:
            reject_engine_owned_metadata(getattr(run_data, "meta_data", None))

        with SessionLocal() as db:
            # Serialize admission against account quarantine in this transaction.
            # Canonical lock order: User -> erasure receipt -> Thread.
            require_mutable_user(db, user_id)

            # Acquire the per-thread mutex before any consistent
            # read in this transaction. A waiter therefore creates
            # its read snapshot only after the previous creator
            # commits and releases the Thread row.
            self._lock_thread_for_run_creation(
                db,
                run_data.thread_id,
                user_id,
            )

            assistant = (
                db.query(Assistant)
                .filter(Assistant.id == run_data.assistant_id)
                .first()
            )
            if not assistant:
                raise HTTPException(status_code=404, detail="Assistant not found")

            # ── Cross-resource ownership check ──────────────────────────────
            self._assert_assistant_access(
                assistant,
                user_id,
                is_protected_key=is_protected_key,
            )

            # Resolve tools: explicit Run override or Assistant defaults.
            tools_override = getattr(run_data, "tools", None)
            # A Run may leave the Assistant's coding tool out, never add it or change it
            # (spec 016, INV-COD-01): the mode and the environment are the Assistant's.
            refusal = coding_tool.run_tools_refusal(
                tools_override, assistant.tool_configs
            )
            if refusal is not None:
                raise HTTPException(status_code=422, detail=refusal)
            effective_tools = (
                tools_override
                if tools_override is not None
                else (assistant.tool_configs or [])
            )
            # One stored before the two were refused together starts no Run with both.
            research = getattr(assistant, "deep_research", False)
            if research and coding_tool.coding_entries(effective_tools):
                raise HTTPException(
                    status_code=422, detail=coding_tool.TEXT_NO_RESEARCH
                )

            # Resolve exactly once. An explicit blank override is invalid;
            # it must not silently fall back to the Assistant.
            requested_model = getattr(run_data, "model", None)
            effective_model = (
                requested_model if requested_model is not None else assistant.model
            )
            if not isinstance(effective_model, str) or not effective_model.strip():
                raise HTTPException(
                    status_code=422,
                    detail="A non-blank Run or Assistant model is required.",
                )
            effective_model = effective_model.strip()
            effective_model = (
                resolve_managed_model_id(effective_model) or effective_model
            )
            if refused := unserved_reason(effective_model):
                raise HTTPException(status_code=422, detail=refused)

            # Resolve reasoning_effort: explicit Run override must be valid for
            # the effective model; inherited Assistant defaults clear gracefully
            # if this Run overrides the model to one without configurable effort.
            requested_effort = getattr(run_data, "reasoning_effort", None)
            if requested_effort is not None:
                try:
                    effective_reasoning_effort = validate_reasoning_effort(
                        effective_model, requested_effort
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
            else:
                inherited_effort = getattr(assistant, "reasoning_effort", None)
                try:
                    effective_reasoning_effort = validate_reasoning_effort(
                        effective_model, inherited_effort
                    )
                except ValueError:
                    effective_reasoning_effort = None

            settings = run_settings(run_data, assistant, model=effective_model)
            refuse_unstorable(
                Run,
                {
                    "model": effective_model,
                    "instructions": run_data.instructions,
                    "tool_resources": settings.get("tool_resources"),
                    "meta_data": run_data.meta_data,
                },
            )

            new_run = Run(
                id=UtilsInterface.IdentifierService.generate_run_id(),
                user_id=user_id,
                assistant_id=run_data.assistant_id,
                thread_id=run_data.thread_id,
                status=StatusEnum.queued,
                model=effective_model,
                reasoning_effort=effective_reasoning_effort,
                instructions=run_data.instructions,
                tools=effective_tools,
                max_turns=assistant.max_turns,
                agent_mode=assistant.agent_mode,
                meta_data=run_data.meta_data or {},
                **settings,
                created_at=int(time.time()),
                expires_at=int(time.time() + 3600),
                object="thread.run",
            )

            db.add(new_run)
            db.commit()
            db.refresh(new_run)
            self.logger.info("Run created successfully: %s", new_run.id)
            return self._to_read_model(new_run)

    def run_settings_of(self, run_id: str) -> dict:
        """The settings that the Run's admission recorded, as its row holds them, for the engine:
        the read model puts a value where the row has none (INV-RUN-14)."""
        with SessionLocal() as db:
            run = self._get_run_or_404(run_id, db)
            return {
                "temperature": run.temperature,
                "top_p": run.top_p,
                "max_completion_tokens": run.max_completion_tokens,
                "tool_resources": self._ensure_dict(run.tool_resources),
            }

    def retrieve_run(
        self,
        run_id: str,
        *,
        user_id: Optional[str] = None,
    ) -> validator.RunReadDetailed:
        """
        Fetch a run by ID.

        user_id is optional:
          - Pass it from user-facing router endpoints to enforce ownership (a run
            that is not the caller's answers 404, like a missing one).
          - Omit it from internal orchestration callers (NativeExecutionService,
            OrchestratorCore) that need to poll any run regardless of ownership.
        """
        with SessionLocal() as db:
            run = self._get_run_or_404(run_id, db)

            # ── Ownership check (user-facing calls only) ─────────────────────
            if user_id is not None:
                self._assert_owner(run, user_id)

            base_data = self._to_read_model(run, public=user_id is not None).dict()
            if user_id is not None and usage_readable():
                # Lazy import keeps disabled runtimes compatible with the old
                # ORM wheel. Do not swallow a missing table or DB read failure.
                from src.api.entities_api.services.inference_usage_query_service import (
                    summarize_run_usage,
                )

                summary = summarize_run_usage(db, owner_user_id=user_id, run_id=run.id)
                if summary["attempt_count"]:
                    base_data["usage"] = summary
            return validator.RunReadDetailed(**base_data, actions=[])

    @staticmethod
    def _apply_status_transition(
        run: Run,
        new_status: StatusEnum,
    ) -> None:
        """Apply one coherent Run execution-epoch status transition.

        ``run_id`` remains the durable logical identity. Terminal timestamps
        describe the current execution epoch and therefore move together
        with status rather than being maintained by unrelated callers.
        """
        previous_status = run.status

        if not isinstance(previous_status, StatusEnum):
            try:
                previous_status = StatusEnum(previous_status)
            except (TypeError, ValueError):
                previous_status = None

        now = int(time.time())
        run.status = new_status

        if new_status == StatusEnum.completed:
            if previous_status != StatusEnum.completed or run.completed_at is None:
                run.completed_at = now

            run.failed_at = None
            run.cancelled_at = None
            run.last_error = None
            run.incomplete_details = None
            return

        if new_status == StatusEnum.failed:
            if previous_status != StatusEnum.failed or run.failed_at is None:
                run.failed_at = now

            run.completed_at = None
            run.cancelled_at = None
            return

        if new_status == StatusEnum.cancelled:
            if previous_status != StatusEnum.cancelled or run.cancelled_at is None:
                run.cancelled_at = now

            run.completed_at = None
            run.failed_at = None
            run.last_error = None
            run.incomplete_details = None
            return

        if new_status == StatusEnum.expired:
            # expires_at is the lease/deadline field; do not rewrite it
            # into an observed-expiry timestamp.
            run.completed_at = None
            run.failed_at = None
            run.cancelled_at = None
            run.last_error = None
            run.incomplete_details = None
            return

        # Re-entering an active execution epoch from a terminal state must
        # not leave contradictory terminal metadata attached to the Run.
        if previous_status in TERMINAL_RUN_STATUSES:
            run.completed_at = None
            run.failed_at = None
            run.cancelled_at = None
            run.last_error = None
            run.incomplete_details = None

    @staticmethod
    def _transition_with_artifact_recovery(
        db: Session, run: Run, status: StatusEnum
    ) -> None:
        """Caller owns the Run row lock and commits both lifecycle and history."""
        RunService._apply_status_transition(run, status)
        if status in TERMINAL_RUN_STATUSES:
            from src.api.entities_api.services.generated_artifact_history import (
                recover_terminal_generated_artifacts,
            )

            recover_terminal_generated_artifacts(db, run)
            # Spec 014: an Agent Mode Run ends its ledger attempt in this transaction, so the
            # Run's status and its recorded outcome cannot differ, whoever ends the Run.
            harness_hooks.run_transitioned(db, run, status.value)
            # Spec 016: its coding sessions close once that transaction commits (PI-16).
            coding_tool.close_after_commit(
                db,
                run,
                "cancelled" if status == StatusEnum.cancelled else "run_ended",
            )

    @staticmethod
    def _lock_thread_for_status_write(db: Session, thread_id: Optional[str]) -> None:
        """Take the Thread row that admission uses as its per-thread mutex (INV-RUN-01).

        A write that makes a Run active takes it before the Run's own row, in the order
        admission uses (User -> erasure receipt -> Thread), so that a Run that resumes and a
        Run that is admitted cannot both pass their checks. Only the key is read; the lock is
        what the write needs from the row.
        """
        if thread_id is None:
            return
        db.query(Thread.id).filter(Thread.id == thread_id).with_for_update().first()

    @staticmethod
    def _refuse_a_second_active_run(run: Run) -> None:
        """A finished Run resumes only when no Run of its Thread is active (INV-RUN-01).

        The caller holds the Thread lock. The Thread's Runs are read in a transaction of their
        own, begun after that lock, so that they are current whatever the caller's isolation
        level is: under REPEATABLE READ its snapshot began with its first read, before the lock,
        and would not show a Run that was admitted in between.
        """
        if run.thread_id is None:
            return
        with SessionLocal() as fresh:
            active = (
                fresh.query(Run.id)
                .filter(
                    Run.thread_id == run.thread_id,
                    Run.status.notin_(TERMINAL_RUN_STATUSES),
                )
                .first()
            )
        if active is not None:
            raise HTTPException(
                status_code=409,
                detail="Thread already has a non-terminal run.",
            )

    def update_run_status(
        self,
        run_id: str,
        new_status: str,
        *,
        harness_epoch_id: Optional[str] = None,
    ) -> validator.Run:
        """Canonical Run execution-epoch status transition writer.

        ``harness_epoch_id`` is the execution attempt of the engine that writes (spec 014): a
        write from an attempt that a newer one superseded is refused.

        User-facing access control is enforced by the router. Internal
        orchestration callers use the same transition primitive so status
        and terminal timestamps cannot drift independently.

        A finished Run may resume for a new execution attempt, but not while
        another Run of its Thread is active: admission refuses a second active
        Run with 409 and so does a resume.
        """
        with SessionLocal() as db:
            read_committed(db)
            run = self._get_run_or_404(run_id, db)

            try:
                status = StatusEnum(new_status)
            except ValueError:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid status: {new_status}",
                )

            if status not in TERMINAL_RUN_STATUSES:
                # A Run may resume after an SDK handoff or a terminal epoch.
                # Resolve its owner first, then lock User -> receipt -> Thread
                # -> Run. The Thread comes before the Run because the Run's
                # status, and so whether this is a resume, is only known once
                # the Run is locked.
                owner_id = run.user_id
                if not owner_id:
                    raise HTTPException(409, "Run has no owner.")
                require_mutable_user(db, owner_id)
                self._lock_thread_for_status_write(db, run.thread_id)
                run = (
                    db.query(Run)
                    .filter(Run.id == run_id)
                    .populate_existing()
                    .with_for_update()
                    .first()
                )
                if run is None:
                    raise HTTPException(404, "Run not found")
                if run.user_id != owner_id:
                    raise HTTPException(409, "Run ownership changed.")

            else:
                run = (
                    db.query(Run)
                    .filter(Run.id == run_id)
                    .populate_existing()
                    .with_for_update()
                    .one()
                )

            # A writer of a superseded generation (spec 014) stops here, under the Run lock and
            # before anything else is decided on its behalf.
            harness_hooks.assert_current(db, run_id, harness_epoch_id)

            # Cancellation is irreversible for this logical Run. A stale
            # provider thread must not revive it or overwrite it with success.
            if (
                str(getattr(run.status, "value", run.status)) == "cancelled"
                and status != StatusEnum.cancelled
            ):
                raise HTTPException(409, "Cancelled Run cannot transition")

            # A finished Run that resumes must not sit beside an active one (INV-RUN-01).
            if (
                status not in TERMINAL_RUN_STATUSES
                and run.status in TERMINAL_RUN_STATUSES
            ):
                self._refuse_a_second_active_run(run)

            # Terminal reconciliation remains available during quarantine.
            self._transition_with_artifact_recovery(db, run, status)

            db.commit()
            db.refresh(run)
            return self._to_read_model(run)

    def update_run_fields(
        self,
        run_id: str,
        *,
        user_id: Optional[str] = None,
        harness_epoch_id: Optional[str] = None,
        **kwargs,
    ) -> validator.Run:
        """
        Targeted field update for mid-run lifecycle writes.

        Accepts any subset of MUTABLE_RUN_FIELDS. All other kwargs are silently
        ignored so callers cannot accidentally corrupt structural columns.
        Usage and the terminal timestamps (TERMINAL_TIMESTAMP_FIELDS) are explicit
        exceptions that answer 422: usage is read-only and must come from the
        inference attempt ledger, and only a status transition writes a terminal
        timestamp.

        user_id is optional:
          - Pass it from the user-facing PATCH router to enforce ownership.
          - Omit it from internal orchestration callers (NativeExecutionService)
            that update lifecycle fields on behalf of the run engine. The engine
            is refused (409) once the Run is cancelled: what it would then report
            as a failure is the cancel, and a cancelled Run has none (INV-RUN-04).

        Usage:
            svc.update_run_fields(run_id, user_id=uid, started_at=int(time.time()))
            svc.update_run_fields(run_id, current_turn=2)
        """
        if "usage" in kwargs:
            raise HTTPException(422, "Run usage is read-only.")

        if TERMINAL_TIMESTAMP_FIELDS & kwargs.keys():
            raise HTTPException(
                422, "Run completion and failure times are set by status transitions."
            )

        safe = {k: v for k, v in kwargs.items() if k in MUTABLE_RUN_FIELDS}

        # A user-facing write (it carries the caller) may not name an engine-owned key, nor a
        # column the engine counts a limit against; the engine's own writes carry no caller
        # (INV-AUT-03, INV-AUT-14).
        if user_id is not None:
            reject_engine_owned_metadata(safe.get("meta_data"))
            reject_engine_owned_fields(safe)
            reject_cleared_metadata(safe)
            refuse_unstorable(Run, safe)

        if not safe:
            self.logger.warning(
                "update_run_fields called for %s with no valid fields: %s",
                run_id,
                list(kwargs.keys()),
            )
            return self.retrieve_run(run_id, user_id=user_id)

        with SessionLocal() as db:
            # The Run's row, and then the attempt that the check takes (PI-22).
            run = db.query(Run).filter(Run.id == run_id).with_for_update().first()
            if run is None:
                raise HTTPException(status_code=404, detail="Run not found")
            harness_hooks.assert_current(db, run_id, harness_epoch_id)

            # ── Ownership check (user-facing calls only) ─────────────────────
            if user_id is not None:
                self._assert_owner(run, user_id)
                reject_deleted_conversation(run)
            elif run.status == StatusEnum.cancelled:
                raise HTTPException(409, "Cancelled Run cannot transition")

            for field, value in safe.items():
                # Special case: meta_data always merges, never replaces
                if field == "meta_data" and isinstance(value, dict):
                    current = self._ensure_dict(run.meta_data)
                    current.update(value)
                    run.meta_data = current
                else:
                    setattr(run, field, value)

            db.commit()
            db.refresh(run)
            self.logger.info("Run %s fields updated: %s", run_id, list(safe.keys()))
            return self._to_read_model(run)

    def list_runs(
        self,
        *,
        user_id: str,
        limit: int = 20,
        order: str = "asc",
        thread_id: Optional[str] = None,
        status_filter: Optional[StatusEnum] = None,
        after: Optional[str] = None,
    ) -> Tuple[List[validator.Run], bool]:
        """List this user's runs, also of one thread or status; use the last ID as `after`."""
        with SessionLocal() as db:
            q = db.query(Run).filter(Run.user_id == user_id)
            if thread_id:
                q = q.filter(Run.thread_id == thread_id)
            listed = q
            if status_filter is not None:
                listed = q.filter(Run.status == status_filter)

            # The cursor may have left the status since its page was read.
            return self._page(listed, q, limit=limit, order=order, after=after)

    def list_runs_by_assistant_id(
        self,
        assistant_id: str,
        *,
        user_id: str,
        limit: int = 20,
        order: str = "desc",
        after: Optional[str] = None,
    ) -> Tuple[List[validator.Run], bool]:
        """List this user's runs for an assistant; use the last ID as `after`."""
        if not 1 <= limit <= 100:
            raise HTTPException(422, "limit must be between 1 and 100")

        if order not in ("asc", "desc"):
            raise HTTPException(422, "order must be 'asc' or 'desc'")

        with SessionLocal() as db:
            query = db.query(Run).filter(
                Run.user_id == user_id,
                Run.assistant_id == assistant_id,
            )
            return self._page(query, query, limit=limit, order=order, after=after)

    def _page(
        self, listed, cursors, *, limit: int, order: str, after: Optional[str]
    ) -> Tuple[List[validator.Run], bool]:
        """One page of ``listed`` in ``order``, from after the Run ``after``, which must be one
        of ``cursors``, and whether there is more."""
        if after is not None:
            cursor = (
                cursors.with_entities(Run.id, Run.created_at)
                .filter(Run.id == after)
                .first()
            )

            if cursor is None or cursor.created_at is None:
                raise HTTPException(422, "Invalid pagination cursor")

            if order == "asc":
                listed = listed.filter(
                    (Run.created_at > cursor.created_at)
                    | ((Run.created_at == cursor.created_at) & (Run.id > cursor.id))
                )
            else:
                listed = listed.filter(
                    (Run.created_at < cursor.created_at)
                    | ((Run.created_at == cursor.created_at) & (Run.id < cursor.id))
                )

        ordering = (
            (Run.created_at.asc(), Run.id.asc())
            if order == "asc"
            else (Run.created_at.desc(), Run.id.desc())
        )

        rows = listed.order_by(*ordering).limit(limit + 1).all()

        return (
            [self._to_read_model(run) for run in rows[:limit]],
            len(rows) > limit,
        )

    def cancel_run(self, run_id: str, *, user_id: str) -> validator.Run:
        with SessionLocal() as db:
            read_committed(db)
            run = (
                db.query(Run)
                .filter(Run.id == run_id)
                .populate_existing()
                .with_for_update()
                .one_or_none()
            )
            if run is None:
                raise HTTPException(status_code=404, detail="Run not found")

            # ── Ownership check ──────────────────────────────────────────────
            self._assert_owner(run, user_id)

            if run.status in TERMINAL_RUN_STATUSES:
                raise HTTPException(status_code=400, detail="Run is already finished")

            self._transition_with_artifact_recovery(db, run, StatusEnum.cancelled)

            db.commit()
            db.refresh(run)
            return self._to_read_model(run)

    def update_run(
        self,
        run_id: str,
        new_metadata: Dict[str, Any],
        *,
        user_id: Optional[str] = None,
    ) -> validator.Run:
        if user_id is not None:
            reject_engine_owned_metadata(new_metadata)
            refuse_unstorable(Run, {"meta_data": new_metadata})

        with SessionLocal() as db:
            # The Run's row, as every writer of a Run takes it (PI-22): the engine writes keys
            # of its own into the same object, and a merge into a copy read before loses them.
            read_committed(db)
            row = db.query(Run).filter(Run.id == run_id).populate_existing()
            run = row.with_for_update().one_or_none()
            if run is None:
                raise HTTPException(status_code=404, detail="Run not found")

            # ── Ownership check ──────────────────────────────────────────────
            # A run that is not the caller's answers like a missing one (404).
            if user_id is not None:
                self._assert_owner(run, user_id)
                reject_deleted_conversation(run)

            current = self._ensure_dict(run.meta_data)
            current.update(self._ensure_dict(new_metadata))
            run.meta_data = current

            db.commit()
            db.refresh(run)
            return self._to_read_model(run)
