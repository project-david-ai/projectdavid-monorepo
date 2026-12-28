import asyncio
import hashlib
import json
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urldefrag

from projectdavid_common import ValidationInterface
from projectdavid_common.validation import StatusEnum
from projectdavid_orm.projectdavid_orm.execution_ledger import (
    ExecutionActor,
    ExecutionEvent,
    RunDelegation,
    RunExecutionEpoch,
)
from sqlalchemy import select

from src.api.entities_api.cache.scratchpad_cache import ScratchpadCache
from src.api.entities_api.cache.web_cache import WebSessionCache
from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.db.isolation import read_committed
from src.api.entities_api.dependencies import get_redis_sync
from src.api.entities_api.harness.errors import HarnessEnded
from src.api.entities_api.models.models import Action, Message, Run, Thread, VectorStore
from src.api.entities_api.services.actions_service import ActionService
from src.api.entities_api.services.agent_egress_client import agent_egress_run
from src.api.entities_api.services.assistants_service import AssistantService
from src.api.entities_api.services.erasure_state import require_mutable_user
from src.api.entities_api.services.execution_ledger_service import (
    ExecutionLedgerService,
)
from src.api.entities_api.services.logging_service import LoggingUtility
from src.api.entities_api.services.message_service import MessageService
from src.api.entities_api.services.request_activity import run_tracked_sync
from src.api.entities_api.services.runs_service import RunService
from src.api.entities_api.services.scratchpad_service import ScratchpadService
from src.api.entities_api.services.threads_service import ThreadService
from src.api.entities_api.services.web_reader import UniversalWebReader

LOG = LoggingUtility()
_RESULT_UNSET = object()
_RESEARCH_SEARCH_LIMIT = 3


def _research_search_window(rows, run_id):
    """Count admitted searches and blocked attempts since this run's last read.

    Only a recorded retrieval outcome resets the window; scratchpad activity,
    cached-page navigation, and other workers' activity cannot reset it.
    """
    searches = blocked = 0
    for event in reversed(rows):
        if event.details.get("checkpoint_id") != run_id:
            continue
        if event.event_type == "research_retrieval":
            break
        if event.event_type == "research_search_blocked":
            blocked += 1
        elif (
            event.event_type == "research_tool_admitted"
            and event.details.get("tool_name") == "perform_web_search"
        ):
            searches += 1
    return searches, blocked


_RESEARCH_PAGE_TOOLS = {"read_web_page", "search_web_page", "scroll_web_page"}
_RESEARCH_EXCERPT_LIMIT = 6000
_RESEARCH_INVENTORY_LIMIT = 24000


def _research_url_digest(url):
    return hashlib.sha256(urldefrag(url)[0].encode()).hexdigest()


def _research_payload_digest(url, content):
    return hashlib.sha256(
        json.dumps([url, content], ensure_ascii=False).encode()
    ).hexdigest()


def _research_message_record(db, *, owner_id, run_id, action_id, message_id, call_id):
    """Resolve only the persisted, correlated output of a successful page tool."""
    if not all(
        isinstance(v, str) and v for v in (run_id, action_id, message_id, call_id)
    ):
        return None
    run = db.get(Run, run_id)
    action = db.get(Action, action_id)
    message = db.get(Message, message_id)
    if run is None or action is None or message is None or run.user_id != owner_id:
        return None
    thread = db.get(Thread, run.thread_id)
    if thread is None or thread.owner_id != owner_id:
        return None
    if (
        action.run_id != run_id
        or action.tool_name not in _RESEARCH_PAGE_TOOLS
        or getattr(action.status, "value", action.status) != "completed"
        or action.tool_call_id != call_id
        or message.thread_id != run.thread_id
        or message.role != "tool"
        or message.tool_call_id != call_id
    ):
        return None
    metadata = message.meta_data
    if (
        not isinstance(metadata, dict)
        or metadata.get("action_id") != action_id
        or metadata.get("is_error") is not False
    ):
        return None
    args = action.function_args
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return None
    url = args.get("url") if isinstance(args, dict) else None
    content = message.content
    if (
        not isinstance(url, str)
        or not url.startswith(("http://", "https://"))
        or not isinstance(content, str)
        or not content.strip()
        or content.lstrip().startswith("❌ ")
    ):
        return None
    return {"url": url, "tool": action.tool_name, "content": content, "run_id": run_id}


def _research_inventory(db, rows, *, owner_id, run_id, root_id):
    """Recover scoped evidence from the original transcript, not worker reports.

    Ledger events carry opaque message/action references and a payload digest.
    Missing, modified or out-of-scope records are not included.
    """
    verified = set()
    sources = {}
    for event in rows:
        origin = event.details.get("checkpoint_id")
        if run_id != root_id and origin != run_id:
            continue
        if (
            event.event_type == "research_retrieval"
            and event.details.get("status") == "success"
        ):
            verified.add((origin, event.evidence_sha256))
        if event.event_type != "research_excerpt":
            continue
        record = _research_message_record(
            db,
            owner_id=owner_id,
            run_id=origin,
            action_id=event.action_id_snapshot,
            message_id=event.evidence_ref,
            call_id=event.tool_call_id_snapshot,
        )
        if record is None:
            continue
        url, content = record["url"], record["content"]
        if (
            (origin, _research_url_digest(url)) not in verified
            or record["tool"] != event.details.get("tool_name")
            or _research_payload_digest(url, content) != event.evidence_sha256
        ):
            continue
        # Keep exact URLs; never truncate one into a different citation.
        if len(url) > 2048:
            continue
        item = {
            "url": url,
            "tool": record["tool"],
            "excerpt": content[:_RESEARCH_EXCERPT_LIMIT],
        }
        bucket = sources.setdefault(url, [])
        if item not in bucket:
            bucket.append(item)
    # Give each distinct source a first opportunity before adding extra excerpts.
    # Keyword matches normally contain more relevant evidence than page zero.
    for bucket in sources.values():
        bucket.sort(
            key=lambda item: {
                "search_web_page": 0,
                "scroll_web_page": 1,
                "read_web_page": 2,
            }[item["tool"]]
        )
    selected = []
    used = 2  # JSON list brackets
    while any(sources.values()):
        for bucket in sources.values():
            if not bucket:
                continue
            item = bucket.pop(0)
            # Bound the first pass fairly even for many sources. Escaping counts
            # towards the actual serialized character budget.
            item["excerpt"] = item["excerpt"][
                : max(600, min(_RESEARCH_EXCERPT_LIMIT, 20000 // len(sources)))
            ]
            size = len(json.dumps(item, ensure_ascii=False)) + (2 if selected else 0)
            if used + size <= _RESEARCH_INVENTORY_LIMIT:
                selected.append(item)
                used += size
    return selected


class NativeExecutionService:
    """
    Helper service to manage native database executions, bypassing the HTTP SDK.

    Provides async-friendly wrappers around:
      - Assistant CRUD                         (create_assistant, retrieve_assistant,
                                                delete_assistant)
      - Action and Message operations          (create, update, submit)
      - File retrieval                         (get_file_as_base64_internal_sync,
                                                get_file_as_base64_internal)
      - Vector store lookups                   (get_vector_store)
      - Web reading                            (read_url, scroll_url,
                                                search_url)

    All web-reader calls are routed through UniversalWebReader, which offloads
    network I/O to the remote browserless/chromium container so this service
    stays secure and lightweight.
    """

    #: The Run that the engine of this service executes (see ``__init__``).
    run_id: Optional[str] = None

    def __init__(self):
        # The harness session of the Agent Mode Run that the engine of this service executes,
        # set by the engine while it holds the session (spec 014). Every write below that
        # changes a Run or an Action carries its attempt, so that a worker that a newer
        # attempt superseded cannot land a write. None for ordinary chat.
        self.harness = None
        # The Run that the engine of this service executes, set by the engine for the length
        # of the Run and recorded on every tool message that it writes (INV-IAM-16).
        self.run_id = None
        self.action_svc = ActionService()
        self.assistant_svc = AssistantService()
        self.run_svc = RunService()
        self.thread_svc = ThreadService()
        self.message_svc = MessageService()
        self.val_interface = ValidationInterface()

        redis = get_redis_sync()

        self.scratchpad_svc = ScratchpadService(cache=ScratchpadCache(redis=redis))
        self.web_reader = UniversalWebReader(cache_service=WebSessionCache(redis=redis))
        # Run id -> owner, read once from the Run row (the owner of a Run never changes).
        self._run_owners: Dict[str, str] = {}

    async def assert_assistant_access(
        self,
        assistant_id: str,
        user_id: str,
        *,
        is_protected_key: bool = False,
    ) -> None:
        """
        Authorize inference against an assistant.

        Protected assistants require their exact owner and an authenticated
        protected service key. Ordinary assistants retain existing owner/
        shared-user access rules. Missing, protected and foreign assistants all
        answer 404, so inference never confirms that another tenant's assistant
        exists (INV-IAM-08).
        """
        from fastapi import HTTPException

        from src.api.entities_api.models.models import Assistant

        def _check():
            with SessionLocal() as db:
                assistant = (
                    db.query(Assistant)
                    .filter(
                        Assistant.id == assistant_id,
                        Assistant.deleted_at.is_(None),
                    )
                    .first()
                )

                if not assistant:
                    raise HTTPException(status_code=404, detail="Assistant not found.")

                # Protected assistants are accessible only through the owning
                # user's protected service credential. Sharing never applies.
                if assistant.is_protected:
                    if not is_protected_key or assistant.owner_id != user_id:
                        raise HTTPException(
                            status_code=404, detail="Assistant not found."
                        )
                    return

                is_owner = assistant.owner_id == user_id
                is_shared = any(u.id == user_id for u in assistant.users)

                if not is_owner and not is_shared:
                    LOG.warning(
                        "[ACCESS GUARD] User %s attempted inference against assistant %s owned by %s",
                        user_id,
                        assistant_id,
                        assistant.owner_id,
                    )
                    raise HTTPException(status_code=404, detail="Assistant not found.")

        await run_tracked_sync(_check)

    @staticmethod
    async def resolve_provider_key_for_inference(
        *,
        provider_key_id: str,
        user_id: str,
        provider: str,
    ) -> str:
        """Resolve a registered inference key natively, without an SDK round-trip."""
        from src.api.entities_api.services.provider_key_service import (
            ProviderKeyService,
        )

        return await run_tracked_sync(
            ProviderKeyService().resolve_for_inference,
            provider_key_id=provider_key_id,
            user_id=user_id,
            provider=provider,
        )

    # ------------------------------------------------------------------
    # Assistant
    # ------------------------------------------------------------------

    async def create_assistant(
        self,
        user_id: str,
        name: str,
        model: str = "gpt-oss-120b",
        description: str = "",
        instructions: str = "",
        tools: Optional[List] = None,
        tool_resources: Optional[Dict] = None,
        meta_data: Optional[Dict] = None,
        web_access: bool = False,
        deep_research: bool = False,
        engineer: bool = False,
        agent_mode: bool = False,
        decision_telemetry: bool = False,
        max_turns: int = 1,
        temperature: Optional[float] = None,
        top_p: Optional[float] = None,
        response_format: str = "text",
        max_tokens: Optional[int] = None,
    ) -> Any:
        """
        Create an assistant record via AssistantService, bypassing the HTTP SDK.
        """
        kwargs = {
            "name": name,
            "model": model,
            "description": description,
            "instructions": instructions,
            "tools": tools or [],
            "tool_resources": tool_resources or {},
            "meta_data": meta_data or {},
            "web_access": web_access,
            "deep_research": deep_research,
            "engineer": engineer,
            "agent_mode": agent_mode,
            "decision_telemetry": decision_telemetry,
            "max_turns": max_turns,
            "response_format": response_format,
        }

        if temperature is not None:
            kwargs["temperature"] = temperature
        if top_p is not None:
            kwargs["top_p"] = top_p

        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens

        req = self.val_interface.AssistantCreate(**kwargs)
        return await run_tracked_sync(self.assistant_svc.create_assistant, req, user_id)

    async def retrieve_assistant(self, assistant_id: str) -> Any:
        return await run_tracked_sync(
            self.assistant_svc.retrieve_assistant_internal, assistant_id
        )

    async def delete_assistant(
        self,
        assistant_id: str,
        user_id: str,
        permanent: bool = False,
    ) -> None:
        return await run_tracked_sync(
            self.assistant_svc.delete_assistant,
            assistant_id,
            user_id,
            permanent,
        )

    # ------------------------------------------------------------------
    # File retrieval  (owner-scoped internal path)
    # ------------------------------------------------------------------

    def get_file_as_base64_internal_sync(
        self, file_id: str, *, user_id: str
    ) -> Optional[str]:
        """
        Synchronous owner-scoped internal file retrieval — returns BASE64 or None.

        Not for message attachment hydration; that path must use owner-scoped
        FileService retrieval through MessageService.

        FileService is lazy-imported here to avoid a circular import:
          NativeExecutionService → MessageService → NativeExecutionService

        Returns None (never raises) when ``user_id`` is missing, does not own
        the file, the file is missing or soft-deleted, or storage retrieval fails.
        """
        if not isinstance(user_id, str) or not user_id.strip():
            return None

        # Lazy import: FileService → SambaClient → heavy deps; also avoids
        # the NativeExec → MessageService → NativeExec circular import chain.
        from src.api.entities_api.services.file_service import FileService

        try:
            with SessionLocal() as db:
                file_svc = FileService(db)
                return file_svc.get_file_as_base64_internal(file_id, user_id=user_id)
        except Exception as e:
            LOG.warning(
                "NativeExec ▸ get_file_as_base64_internal_sync failed (%s).",
                type(e).__name__,
            )
            return None

    async def get_file_as_base64_internal(
        self, file_id: str, *, user_id: str
    ) -> Optional[str]:
        """
        Async wrapper — requires the originating tenant's ``user_id``.
        """
        if not isinstance(user_id, str) or not user_id.strip():
            return None
        return await run_tracked_sync(
            self.get_file_as_base64_internal_sync, file_id, user_id=user_id
        )

    # ------------------------------------------------------------------
    # Vector Store
    # ------------------------------------------------------------------

    async def get_vector_store(self, vector_store_id: str, *, owner_id: str) -> Any:
        """Fetch active store metadata only for the authenticated run owner."""
        if not isinstance(owner_id, str) or not owner_id.strip():
            return None

        def _fetch():
            with SessionLocal() as db:
                require_mutable_user(db, owner_id)
                store = db.execute(
                    select(VectorStore)
                    .where(
                        VectorStore.id == vector_store_id,
                        VectorStore.user_id == owner_id,
                        VectorStore.deleted_at.is_(None),
                        VectorStore.status == StatusEnum.active,
                    )
                    .with_for_update()
                ).scalar_one_or_none()
                return (
                    ValidationInterface.VectorStoreRead.model_validate(store)
                    if store is not None
                    else None
                )

        return await run_tracked_sync(_fetch)

    # ------------------------------------------------------------------
    # Action / Message Operations
    # ------------------------------------------------------------------

    @staticmethod
    def _coerce_function_args(function_args: Any) -> Dict[str, Any]:
        if function_args is None:
            return {}
        if isinstance(function_args, dict):
            return function_args
        if isinstance(function_args, str):
            try:
                parsed = json.loads(function_args)
                return parsed if isinstance(parsed, dict) else {"raw": function_args}
            except (json.JSONDecodeError, ValueError):
                return {"raw": function_args}
        return {"raw": str(function_args)}

    async def create_action(
        self,
        tool_name: str,
        run_id: str,
        tool_call_id: Optional[str] = None,
        function_args: Optional[Any] = None,
        decision: Optional[Dict] = None,
        status: Optional[str] = None,
    ) -> Any:
        normalised_args = self._coerce_function_args(function_args)
        harness = self.harness
        req = self.val_interface.ActionCreate(
            tool_name=tool_name,
            run_id=run_id,
            tool_call_id=tool_call_id,
            function_args=normalised_args,
            decision=decision,
            **({"status": status} if status else {}),
            # The turn that asked for the tool is recorded for an Agent Mode Run only.
            **({"turn_index": harness.turn} if harness is not None else {}),
        )
        try:
            return await run_tracked_sync(
                self.action_svc.create_action,
                req,
                **(
                    {"harness_epoch_id": harness.epoch_id}
                    if harness is not None
                    else {}
                ),
            )
        except HarnessEnded:
            # What ``assert_execution_active`` says when it comes first: the engine stops here.
            raise asyncio.CancelledError("Execution or root is terminal") from None

    async def update_action_status(
        self,
        action_id: str,
        status: str,
        *,
        result: Any = _RESULT_UNSET,
    ) -> Any:
        def _update():
            existing = self.action_svc.get_action(action_id)
            persisted_result = existing.result if result is _RESULT_UNSET else result

            req = self.val_interface.ActionUpdate(
                status=status,
                result=persisted_result,
            )
            harness = self.harness
            return self.action_svc.update_action_status(
                action_id,
                req,
                **(
                    {"harness_epoch_id": harness.epoch_id}
                    if harness is not None
                    else {}
                ),
            )

        return await run_tracked_sync(_update)

    async def create_run(
        self,
        assistant_id: str,
        thread_id: str,
        user_id: str,
        meta_data: Optional[Dict] = None,
        model: Optional[str] = None,
        *,
        trusted_metadata: bool = False,
        max_completion_tokens: Optional[int] = None,
    ) -> Any:
        import types

        req = types.SimpleNamespace(
            assistant_id=assistant_id,
            thread_id=thread_id,
            meta_data=meta_data or {},
            model=model,
            instructions=None,
            tools=None,
            temperature=None,
            top_p=None,
            max_completion_tokens=max_completion_tokens,
            tool_resources=None,
            parallel_tool_calls=True,
            response_format="text",
            truncation_strategy=None,
        )

        def _create():
            return self.run_svc.create_run(
                req, user_id=user_id, trusted_metadata=trusted_metadata
            )

        return await run_tracked_sync(_create)

    async def link_research_delegation(
        self,
        *,
        parent_run_id: str,
        child_run_id: str,
        parent_action_id: str,
        worker_assistant_id: str,
        worker_model: str,
    ) -> str:
        """Persist parent Action to child epoch and worker identity."""

        newest_parent_epoch = (
            select(RunExecutionEpoch)
            .where(RunExecutionEpoch.run_id == parent_run_id)
            .order_by(RunExecutionEpoch.epoch_number.desc())
            .limit(1)
        )

        def _link() -> str:
            ledger = ExecutionLedgerService()
            with SessionLocal.begin() as db:
                read_committed(db)
                parent_run = db.execute(
                    select(Run).where(Run.id == parent_run_id)
                ).scalar_one()
                child_run = db.execute(
                    select(Run).where(Run.id == child_run_id)
                ).scalar_one()

                if parent_run.user_id != child_run.user_id:
                    raise RuntimeError("Delegation Run ownership mismatch")

                child_epoch = ledger.reserve_epoch(
                    db,
                    run_id=child_run_id,
                    root_run_id=db.execute(newest_parent_epoch)
                    .scalar_one()
                    .root_run_id,
                )
                # Only now, with the Runs' rows taken: another worker may have begun an attempt.
                parent_epoch = db.execute(newest_parent_epoch).scalar_one()

                child_meta = child_run.meta_data or {}
                if (
                    child_meta.get("root_run_id") != parent_epoch.root_run_id
                    or child_meta.get("parent_run_id") != parent_run_id
                    or child_meta.get("parent_action_id") != parent_action_id
                    or child_epoch.root_run_id != parent_epoch.root_run_id
                ):
                    raise RuntimeError("Child Run has inconsistent delegation ancestry")

                initiator = db.execute(
                    select(ExecutionActor)
                    .where(
                        ExecutionActor.epoch_id == parent_epoch.id,
                        ExecutionActor.execution_role == "research_supervisor",
                    )
                    .order_by(ExecutionActor.reserved_at.desc())
                    .limit(1)
                ).scalar_one_or_none()

                worker_actor = ledger.reserve_actor(
                    db,
                    epoch_id=child_epoch.id,
                    slot="research_worker",
                    execution_role="research_worker",
                    ephemeral=True,
                )

                ledger.activate_actor(
                    db,
                    actor_id=worker_actor.id,
                    assistant_id=worker_assistant_id,
                    model=worker_model,
                )

                already_linked = db.execute(
                    select(RunDelegation.id).where(
                        RunDelegation.child_epoch_id == child_epoch.id
                    )
                ).scalar_one_or_none()

                edge = ledger.link_delegation(
                    db,
                    parent_epoch_id=parent_epoch.id,
                    child_epoch_id=child_epoch.id,
                    parent_action_id=parent_action_id,
                    initiating_actor_id=(
                        initiator.id if initiator is not None else None
                    ),
                )

                if already_linked is None:
                    ledger.append_event(
                        db,
                        epoch_id=parent_epoch.id,
                        actor_id=(initiator.id if initiator is not None else None),
                        event_type="delegation_linked",
                        action_id=parent_action_id,
                        details={
                            "delegation_id": edge.id,
                            "tool_name": "delegate_research_task",
                        },
                    )

                    ledger.append_event(
                        db,
                        epoch_id=child_epoch.id,
                        actor_id=worker_actor.id,
                        event_type="research_worker_assigned",
                        details={"status": "active"},
                    )

                return edge.id

        return await run_tracked_sync(_link)

    async def retire_research_worker_actor(
        self,
        *,
        child_run_id: str,
    ) -> None:
        """Retire worker identity only after its Run is terminal."""

        def _retire() -> None:
            ledger = ExecutionLedgerService()
            with SessionLocal.begin() as db:
                read_committed(db)
                # The Run first, then its attempt, like every writer of a Run's record.
                child = db.execute(
                    select(Run).where(Run.id == child_run_id).with_for_update()
                ).scalar_one()

                state = (
                    child.status.value
                    if hasattr(child.status, "value")
                    else str(child.status)
                )

                if state not in {"completed", "failed", "cancelled", "expired"}:
                    raise RuntimeError("Cannot retire a nonterminal research worker")

                epoch = db.execute(
                    select(RunExecutionEpoch)
                    .where(RunExecutionEpoch.run_id == child_run_id)
                    .order_by(RunExecutionEpoch.epoch_number.desc())
                    .limit(1)
                ).scalar_one()

                actor = db.execute(
                    select(ExecutionActor).where(
                        ExecutionActor.epoch_id == epoch.id,
                        ExecutionActor.slot == "research_worker",
                    )
                ).scalar_one_or_none()

                if actor is None:
                    raise RuntimeError("Missing durable research worker actor")

                if actor.state != "retired":
                    ledger.retire_actor(db, actor_id=actor.id)
                    ledger.append_event(
                        db,
                        epoch_id=epoch.id,
                        actor_id=actor.id,
                        event_type="research_worker_retired",
                        details={"status": state},
                    )

                ledger.complete_epoch(
                    db,
                    epoch_id=epoch.id,
                    terminal_status=state,
                )

        await run_tracked_sync(_retire)

    async def retrieve_run(self, run_id: str) -> Any:
        return await run_tracked_sync(self.run_svc.retrieve_run, run_id)

    async def run_settings_of(self, run_id: str) -> dict:
        return await run_tracked_sync(self.run_svc.run_settings_of, run_id)

    async def assert_execution_active(self, run_id: str) -> None:
        """Check durable lineage, never caller-supplied root metadata."""

        def check():
            with SessionLocal() as db:
                run = db.get(Run, run_id)
                epoch = db.execute(
                    select(RunExecutionEpoch)
                    .where(RunExecutionEpoch.run_id == run_id)
                    .order_by(RunExecutionEpoch.epoch_number.desc())
                    .limit(1)
                ).scalar_one_or_none()
                root = db.get(Run, epoch.root_run_id) if epoch else run
                return bool(
                    run
                    and root
                    and run.user_id == root.user_id
                    and str(getattr(run.status, "value", run.status))
                    not in {"cancelled", "failed", "expired", "completed"}
                    and str(getattr(root.status, "value", root.status))
                    not in {"cancelled", "failed", "expired", "completed"}
                )

        if not await run_tracked_sync(check):
            raise asyncio.CancelledError("Execution or root is terminal")

    async def cancel_execution_tree(self, run_id: str) -> None:
        """Cancel this Run and ledger-linked descendants; never cancel ancestors."""

        def cancel():
            with SessionLocal.begin() as db:
                read_committed(db)
                origin = db.get(Run, run_id)
                if origin is None:
                    return
                epoch = db.execute(
                    select(RunExecutionEpoch)
                    .where(RunExecutionEpoch.run_id == run_id)
                    .order_by(RunExecutionEpoch.epoch_number.desc())
                    .limit(1)
                ).scalar_one_or_none()
                ids = {run_id}
                if epoch and epoch.root_run_id == run_id:
                    ids.update(
                        db.execute(
                            select(RunExecutionEpoch.run_id).where(
                                RunExecutionEpoch.root_run_id == run_id,
                                RunExecutionEpoch.owner_user_id == origin.user_id,
                            )
                        ).scalars()
                    )
                # The workers' Runs and then their root's, the order in which a worker's own
                # delegation and model calls take them.
                for rid in [*sorted(ids - {run_id}), run_id]:
                    run = db.execute(
                        select(Run)
                        .where(Run.id == rid)
                        .execution_options(populate_existing=True)
                        .with_for_update()
                    ).scalar_one()
                    if run.user_id != origin.user_id:
                        raise RuntimeError("Execution ownership mismatch")
                    if str(getattr(run.status, "value", run.status)) not in {
                        "completed",
                        "failed",
                        "cancelled",
                        "expired",
                    }:
                        self.run_svc._transition_with_artifact_recovery(
                            db, run, StatusEnum.cancelled
                        )

        await run_tracked_sync(cancel)

    async def research_control(
        self,
        run_id: str,
        *,
        operation="state",
        tool_name="",
        arguments=None,
        call_id=None,
        url=None,
        success=False,
        action_id=None,
        message_id=None,
        content=None,
    ):
        """Atomic tree budgets in the existing ledger, serialized by the root Run.

        Only digests and machine-readable facts enter the ledger. Source text,
        URLs, prompts and credentials remain in their existing scoped stores.
        """

        def transact():
            ledger = ExecutionLedgerService()
            with SessionLocal.begin() as db:
                read_committed(db)
                epoch = db.execute(
                    select(RunExecutionEpoch)
                    .where(RunExecutionEpoch.run_id == run_id)
                    .order_by(RunExecutionEpoch.epoch_number.desc())
                    .limit(1)
                ).scalar_one()
                ledger._require_admissible_owner(db, epoch.owner_user_id)
                root = db.execute(
                    select(Run).where(Run.id == epoch.root_run_id).with_for_update()
                ).scalar_one()
                run = db.get(Run, run_id)
                if root.user_id != run.user_id or root.user_id != epoch.owner_user_id:
                    raise RuntimeError("Research lineage ownership mismatch")
                if any(
                    str(getattr(r.status, "value", r.status))
                    in {"cancelled", "failed", "expired", "completed"}
                    for r in (run, root)
                ):
                    return {"cancelled": True}
                root_epoch = db.execute(
                    select(RunExecutionEpoch)
                    .where(RunExecutionEpoch.run_id == root.id)
                    .order_by(RunExecutionEpoch.epoch_number.desc())
                    .limit(1)
                ).scalar_one()
                rows = list(
                    db.execute(
                        select(ExecutionEvent)
                        .where(
                            ExecutionEvent.epoch_id == root_epoch.id,
                            ExecutionEvent.event_type.in_(
                                (
                                    "research_tool_admitted",
                                    "research_retrieval",
                                    "research_synthesis",
                                    "research_search_blocked",
                                    "research_excerpt",
                                )
                            ),
                        )
                        .order_by(ExecutionEvent.id)
                    ).scalars()
                )
                tools = [e for e in rows if e.event_type == "research_tool_admitted"]
                retrievals = [e for e in rows if e.event_type == "research_retrieval"]
                # A worker's inaccessible sources must not close sibling workers
                # or the supervisor. Keep the shared evidence and hard budgets
                # tree-wide, but scope the consecutive failure circuit breaker.
                run_retrievals = [
                    e for e in retrievals if e.details.get("checkpoint_id") == run_id
                ]
                searches, blocked = (
                    _research_search_window(rows, run_id)
                    if run_id != root.id
                    else (0, 0)
                )
                deadline = float(root_epoch.created_at) + 300
                reason = None
                if time.time() >= deadline:
                    reason = "deadline"
                elif len(tools) >= 80:
                    reason = "tool_budget"
                elif len(run_retrievals) >= 3 and all(
                    e.details.get("status") == "failed" for e in run_retrievals[-3:]
                ):
                    reason = "unproductive_retrievals"
                elif any(
                    e.event_type == "research_synthesis"
                    and e.details.get("checkpoint_id") == run_id
                    for e in rows
                ):
                    reason = "synthesis"
                elif blocked >= 2:
                    reason = "search_loop"
                result = {
                    "cancelled": False,
                    "closed": bool(reason),
                    "reason": reason,
                    "deadline": deadline,
                    "hard_deadline": deadline + (210 if run_id == root.id else 90),
                    "evidence": [
                        e.evidence_sha256
                        # A worker must establish its own evidence. Only the
                        # supervisor may synthesize across the research tree.
                        for e in (retrievals if run_id == root.id else run_retrievals)
                        if e.details.get("status") == "success"
                    ],
                }
                if operation == "synthesis":
                    result["inventory"] = _research_inventory(
                        db, rows, owner_id=root.user_id, run_id=run_id, root_id=root.id
                    )
                    if not any(
                        e.event_type == "research_synthesis"
                        and e.details.get("checkpoint_id") == run_id
                        for e in rows
                    ):
                        ledger.append_event(
                            db,
                            epoch_id=root_epoch.id,
                            event_type="research_synthesis",
                            details={"checkpoint_id": run_id},
                        )
                elif operation == "tool":
                    args = arguments or {}
                    digest = hashlib.sha256(
                        json.dumps([tool_name, args], sort_keys=True).encode()
                    ).hexdigest()
                    if (
                        tool_name == "delegate_research_task"
                        and sum(e.details.get("tool_name") == tool_name for e in tools)
                        >= 5
                    ):
                        reason = "delegation_budget"
                    if sum(e.evidence_sha256 == digest for e in tools) >= 3:
                        reason = "retry_budget"
                    target = args.get("url")
                    if tool_name == "read_web_page" and isinstance(target, str):
                        target_hash = hashlib.sha256(
                            urldefrag(target)[0].encode()
                        ).hexdigest()
                        if any(
                            e.evidence_sha256 == target_hash
                            and e.details.get("status") == "failed"
                            for e in retrievals
                        ):
                            reason = "inaccessible_url"
                    if (
                        not reason
                        and run_id != root.id
                        and tool_name == "perform_web_search"
                        and searches >= _RESEARCH_SEARCH_LIMIT
                    ):
                        # A rejected search is not an admitted tool call and
                        # must not consume the existing tree-wide tool budget.
                        ledger.append_event(
                            db,
                            epoch_id=root_epoch.id,
                            event_type="research_search_blocked",
                            tool_call_id=call_id,
                            details={"checkpoint_id": run_id},
                        )
                        reason = "search_loop" if blocked else "search_requires_read"
                        if blocked:
                            result["closed"] = True
                    result["allowed"] = not bool(reason)
                    result["reason"] = reason
                    if not reason:
                        ledger.append_event(
                            db,
                            epoch_id=root_epoch.id,
                            event_type="research_tool_admitted",
                            tool_call_id=call_id,
                            evidence_sha256=digest,
                            details={"tool_name": tool_name, "checkpoint_id": run_id},
                        )
                elif operation in {"retrieval", "excerpt"}:
                    # Page navigation may enrich a source already read by this
                    # Run, but never establishes new citation authority or resets
                    # the search/failure circuit breakers.
                    digest = _research_url_digest(url)
                    if operation == "excerpt" and not any(
                        e.evidence_sha256 == digest
                        and e.details.get("status") == "success"
                        for e in run_retrievals
                    ):
                        return result
                    record = None
                    if success and (action_id is not None or message_id is not None):
                        record = _research_message_record(
                            db,
                            owner_id=root.user_id,
                            run_id=run_id,
                            action_id=action_id,
                            message_id=message_id,
                            call_id=call_id,
                        )
                        if (
                            record is None
                            or record["url"] != url
                            or record["content"] != content
                            or record["tool"] != tool_name
                            or (operation == "retrieval")
                            != (tool_name == "read_web_page")
                        ):
                            raise RuntimeError(
                                "Research evidence does not match persisted tool output"
                            )
                    if operation == "retrieval":
                        ledger.append_event(
                            db,
                            epoch_id=root_epoch.id,
                            event_type="research_retrieval",
                            evidence_sha256=digest,
                            details={
                                "status": "success" if success else "failed",
                                "checkpoint_id": run_id,
                            },
                        )
                    if record is not None:
                        ledger.append_event(
                            db,
                            epoch_id=root_epoch.id,
                            event_type="research_excerpt",
                            action_id=action_id,
                            tool_call_id=call_id,
                            evidence_ref=message_id,
                            evidence_sha256=_research_payload_digest(url, content),
                            details={"checkpoint_id": run_id, "tool_name": tool_name},
                        )
                return result

        result = await run_tracked_sync(transact)
        if result.get("cancelled"):
            raise asyncio.CancelledError("Research execution is terminal")
        return result

    async def create_thread(self, user_id: str) -> Any:
        import types

        req = types.SimpleNamespace(participant_ids=[user_id], meta_data=None)
        return await run_tracked_sync(self.thread_svc.create_thread, req, user_id)

    async def create_message(
        self,
        thread_id: str,
        assistant_id: str,
        content: str,
        role: str = "user",
    ) -> Any:
        req = self.val_interface.MessageCreate(
            thread_id=thread_id,
            assistant_id=assistant_id,
            content=content,
            role=role,
        )
        return await run_tracked_sync(self.message_svc.create_message_internal, req)

    async def delete_thread(self, thread_id: str, user_id: str) -> Any:
        return await run_tracked_sync(self.thread_svc.delete_thread, thread_id, user_id)

    # ------------------------------------------------------------------
    # Message history — three distinct paths, use the right one
    # ------------------------------------------------------------------

    async def get_raw_messages(self, thread_id: str) -> list:
        """
        Fetch LEAN message history — plain text content with attachment
        file_id refs preserved as a sibling "attachments" key.

        FOR CACHE USE ONLY — MessageCache async cold-load path calls this.
        Output shape for image messages:
            {"role": "user", "content": "...", "attachments": [{"type": "image", "file_id": "..."}]}

        Never pass this output directly to the LLM — use get_formatted_messages().
        """
        return await run_tracked_sync(
            self.message_svc.get_raw_messages_internal, thread_id
        )

    async def get_formatted_messages(
        self,
        thread_id: str,
        *,
        strict_images: bool = False,
        expected_owner_id: Optional[str] = None,
    ) -> list:
        """
        Fetch fully hydrated messages — image attachments resolved to base64
        Qwen content arrays at call time.

        FOR ORCHESTRATOR / LLM USE ONLY.
        Do NOT use this to populate Redis — use get_raw_messages() instead.
        """
        return await run_tracked_sync(
            self.message_svc.get_formatted_messages_internal,
            thread_id,
            strict_images=strict_images,
            **(
                {"expected_owner_id": expected_owner_id}
                if expected_owner_id is not None
                else {}
            ),
        )

    async def get_identified_messages(
        self,
        thread_id: str,
        *,
        strict_images: bool = False,
        expected_owner_id: Optional[str] = None,
        run_id: Optional[str] = None,
    ) -> list:
        """The LLM path's messages with what a coding Run ``run_id`` needs to know of each: its
        id, its role, what the model is sent for it, whether it is steering, its turn, and what
        the engine kept with a result: the repository's guide, its skills and a task list.

        FOR THE CONDENSATION OF CODING RUNS ONLY (spec 016 phase 3).
        """
        return await run_tracked_sync(
            self.message_svc.get_identified_messages_internal,
            thread_id,
            run_id=run_id,
            strict_images=strict_images,
            **(
                {"expected_owner_id": expected_owner_id}
                if expected_owner_id is not None
                else {}
            ),
        )

    async def hydrate_messages(
        self, msgs: list, *, owner_id: Optional[str] = None
    ) -> list:
        """Legacy cache adapter. The owner must be resolved by trusted Run code.

        Prefer get_formatted_messages(), which derives the owner from the thread.
        Never resolve cached attachment IDs through an unscoped file read.
        """
        from fastapi import HTTPException

        def _do_hydrate():
            hydrated = []
            with SessionLocal() as db:
                for msg in msgs:
                    attachments = msg.get("attachments") or []
                    clean = {k: v for k, v in msg.items() if k != "attachments"}
                    if any(a.get("type") == "image" for a in attachments):
                        if not owner_id:
                            raise HTTPException(
                                status_code=422,
                                detail="Image attachment owner unavailable.",
                            )
                        clean["content"] = self.message_svc._hydrate_attachments(
                            db,
                            msg.get("content", ""),
                            attachments,
                            user_id=owner_id,
                            strict_images=True,
                        )
                    hydrated.append(clean)
            return hydrated

        return await run_tracked_sync(_do_hydrate)

    async def submit_tool_output(
        self,
        thread_id: str,
        assistant_id: str,
        tool_call_id: Optional[str],
        content: str,
        action_id: Optional[str] = None,
        is_error: bool = False,
        *,
        web_media: Optional[Dict[str, Any]] = None,
        coding_guide: Optional[Dict[str, Any]] = None,
        coding_outside: Optional[Dict[str, Any]] = None,
        coding_skills: Optional[Dict[str, Any]] = None,
        coding_tasks: Optional[List[Dict[str, str]]] = None,
    ) -> Any:
        metadata = {"action_id": action_id, "is_error": is_error}
        if coding_guide is not None:
            # What the repository tells agents, kept with the result that brought it: the
            # context builder reads it from here (spec 016, INV-COD-48).
            metadata["coding_guide"] = coding_guide
        if coding_outside is not None:
            # Where the text from outside stands in the content, and what brought it (INV-COD-49).
            metadata["coding_outside"] = coding_outside
        if coding_skills is not None:
            # The repository's skills, kept like its guide (INV-COD-52).
            metadata["coding_skills"] = coding_skills
        if coding_tasks is not None:
            # The Run's task list as this call wrote it (INV-COD-53).
            metadata["coding_tasks"] = coding_tasks
        if web_media is not None:
            if is_error or not action_id or not tool_call_id:
                raise ValueError("Media requires a successful correlated tool action")
            metadata["web_media"] = web_media
        msg_req = self.val_interface.MessageCreate(
            thread_id=thread_id,
            assistant_id=assistant_id,
            role="tool",
            content=content,
            tool_call_id=tool_call_id,
            meta_data=metadata,
        )
        harness = self.harness
        result = await run_tracked_sync(
            self.message_svc.submit_tool_output_internal,
            msg_req,
            **(
                {"run_id": harness.run_id, "harness_epoch_id": harness.epoch_id}
                if harness is not None
                else {"run_id": self.run_id} if self.run_id else {}
            ),
        )

        # Push to Redis so next turn's context build sees this tool message.
        try:
            from src.api.entities_api.cache.message_cache import get_sync_message_cache

            cache = get_sync_message_cache()
            await run_tracked_sync(
                cache.append_message_sync,
                thread_id,
                {"role": "tool", "content": content, "tool_call_id": tool_call_id},
            )
        except Exception as exc:
            LOG.warning("Failed to append tool message to cache: %s", exc)

        return result

    async def submit_failed_tool_execution(
        self,
        tool_name: str,
        run_id: str,
        thread_id: str,
        assistant_id: str,
        tool_call_id: Optional[str],
        error_message: str,
        function_args: Optional[Any] = None,
        decision: Optional[Dict] = None,
    ) -> None:
        action_id = None
        try:
            action = await self.create_action(
                tool_name=tool_name,
                run_id=run_id,
                tool_call_id=tool_call_id,
                function_args=function_args,
                decision=decision,
            )
            action_id = action.id
            await self.update_action_status(action_id, StatusEnum.failed.value)
        except Exception as e:
            LOG.error(
                f"NativeExec ▸ Failed to create/update failure action for {tool_name}: {e}"
            )

        await self.submit_tool_output(
            thread_id=thread_id,
            assistant_id=assistant_id,
            tool_call_id=tool_call_id,
            content=error_message,
            action_id=action_id,
            is_error=True,
        )

    async def update_run_status(self, run_id: str, new_status: str) -> Any:
        harness = self.harness
        return await run_tracked_sync(
            self.run_svc.update_run_status,
            run_id,
            new_status,
            **({"harness_epoch_id": harness.epoch_id} if harness is not None else {}),
        )

    async def update_run_fields(self, run_id: str, **fields) -> Any:
        harness = self.harness
        return await run_tracked_sync(
            self.run_svc.update_run_fields,
            run_id,
            **({"harness_epoch_id": harness.epoch_id} if harness is not None else {}),
            **fields,
        )

    async def save_assistant_message_chunk(
        self,
        thread_id: str,
        content: str,
        role: str,
        assistant_id: str,
        sender_id: str,
        is_last_chunk: bool = True,
        *,
        run_id: Optional[str] = None,
    ) -> Any:
        return await run_tracked_sync(
            self.message_svc.save_assistant_message_chunk,
            thread_id,
            content,
            role,
            assistant_id,
            sender_id,
            is_last_chunk,
            **({"run_id": run_id} if run_id is not None else {}),
        )

    # ------------------------------------------------------------------
    # Web Reader — native wrappers (no SDK, no HTTP round-trip)
    # ------------------------------------------------------------------

    async def _web_reader_for(self, run_id: str) -> UniversalWebReader:
        """
        The web reader with the cache of the Run's owner (INV-AUT-16).

        The tenant is read from the Run row, never from a tool argument, so what one
        tenant's Runs loaded is not what another tenant's Runs scroll or search. This is
        the only place that reaches ``self.web_reader``: the wrappers below go through it.
        """
        owner = self._run_owners.get(run_id)
        if owner is None:

            def _read_owner() -> Optional[str]:
                with SessionLocal() as db:
                    return db.execute(
                        select(Run.user_id).where(Run.id == run_id)
                    ).scalar_one_or_none()

            owner = await run_tracked_sync(_read_owner)
            if not owner:
                raise RuntimeError(f"Run {run_id} has no owning user.")
            self._run_owners[run_id] = owner
        return self.web_reader.for_tenant(owner)

    async def read_url(
        self, url: str, force_refresh: bool = False, *, run_id: str
    ) -> str:
        # Which page a Run opens and what it looks for there is content: no line names it.
        LOG.info("NativeExec ▸ read_url (force_refresh=%s)", force_refresh)
        reader = await self._web_reader_for(run_id)
        # The read's connections are the Run's, for the agent egress plane (spec 017).
        with agent_egress_run(run_id):
            return await reader.read(url, force_refresh=force_refresh)

    async def get_web_favicon(self, url: str, *, run_id: str) -> Optional[str]:
        """Return cached web presentation metadata without network retrieval."""
        reader = await self._web_reader_for(run_id)
        return await reader.get_favicon(url)

    async def scroll_url(self, url: str, page: int, *, run_id: str) -> str:
        LOG.info("NativeExec ▸ scroll_url page=%s", page)
        reader = await self._web_reader_for(run_id)
        return await reader.scroll(url, page)

    async def search_url(self, url: str, query: str, *, run_id: str) -> str:
        LOG.info("NativeExec ▸ search_url")
        reader = await self._web_reader_for(run_id)
        return await reader.search(url, query)

    async def reserve_execution_actor(
        self,
        *,
        run_id: str,
        slot: str,
        execution_role: str,
        ephemeral: bool = True,
    ) -> Dict[str, Any]:
        """Reserve a durable execution actor for a root Run."""

        def _reserve() -> Dict[str, Any]:
            ledger = ExecutionLedgerService()

            with SessionLocal.begin() as db:
                read_committed(db)
                epoch = ledger.reserve_epoch(
                    db,
                    run_id=run_id,
                    root_run_id=run_id,
                )

                actor = ledger.reserve_actor(
                    db,
                    epoch_id=epoch.id,
                    slot=slot,
                    execution_role=execution_role,
                    ephemeral=ephemeral,
                )

                return {
                    "epoch": {
                        "id": epoch.id,
                        "run_id": epoch.run_id,
                        "root_run_id": epoch.root_run_id,
                        "state": epoch.state,
                    },
                    "actor": {
                        "id": actor.id,
                        "epoch_id": actor.epoch_id,
                        "slot": actor.slot,
                        "execution_role": actor.execution_role,
                        "state": actor.state,
                        "assistant_id_snapshot": actor.assistant_id_snapshot,
                        "model_snapshot": actor.model_snapshot,
                    },
                }

        return await run_tracked_sync(_reserve)

    async def activate_execution_actor(
        self,
        *,
        actor_id: str,
        assistant_id: str,
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Attach the actual Assistant identity to a reserved actor."""

        def _activate() -> Dict[str, Any]:
            ledger = ExecutionLedgerService()

            with SessionLocal.begin() as db:
                read_committed(db)
                actor = ledger.activate_actor(
                    db,
                    actor_id=actor_id,
                    assistant_id=assistant_id,
                    model=model,
                )

                return {
                    "id": actor.id,
                    "epoch_id": actor.epoch_id,
                    "state": actor.state,
                    "assistant_id_snapshot": actor.assistant_id_snapshot,
                    "model_snapshot": actor.model_snapshot,
                }

        return await run_tracked_sync(_activate)

    async def retire_execution_actor(
        self,
        *,
        actor_id: str,
    ) -> Dict[str, Any]:
        """Retire an actor while preserving its identity snapshot."""

        def _retire() -> Dict[str, Any]:
            ledger = ExecutionLedgerService()

            with SessionLocal.begin() as db:
                read_committed(db)
                actor = ledger.retire_actor(
                    db,
                    actor_id=actor_id,
                )

                return {
                    "id": actor.id,
                    "epoch_id": actor.epoch_id,
                    "state": actor.state,
                    "assistant_id_snapshot": actor.assistant_id_snapshot,
                }

        return await run_tracked_sync(_retire)

    async def complete_execution_epoch(
        self,
        *,
        epoch_id: str,
        terminal_status: Optional[str] = None,
        status: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Complete an execution epoch using its canonical terminal state."""

        if terminal_status is not None and status is not None:
            if terminal_status != status:
                raise ValueError("Conflicting execution epoch statuses")

        outcome = terminal_status if terminal_status is not None else status

        if hasattr(outcome, "value"):
            outcome = outcome.value

        if outcome is None:
            raise ValueError("A terminal status is required")

        def _complete() -> Dict[str, Any]:
            ledger = ExecutionLedgerService()

            with SessionLocal.begin() as db:
                read_committed(db)
                epoch = ledger.complete_epoch(
                    db,
                    epoch_id=epoch_id,
                    terminal_status=outcome,
                )

                return {
                    "id": epoch.id,
                    "run_id": epoch.run_id,
                    "root_run_id": epoch.root_run_id,
                    "state": epoch.state,
                    "terminal_status": epoch.terminal_status,
                }

        return await run_tracked_sync(_complete)
