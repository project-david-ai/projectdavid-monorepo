import base64
import binascii
import hashlib
import json
import logging
import re
import time
from typing import Any, List, Literal

from fastapi import HTTPException
from projectdavid import Entity
from projectdavid_common import UtilsInterface, ValidationInterface
from projectdavid_orm.projectdavid_orm.models import AssistantMcpTool
from pydantic import BaseModel, Field
from sqlalchemy import Boolean, and_, func, not_, null, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.functions import FunctionElement

from src.api.entities_api.clients.bedrock_models import (
    resolve_managed_model_id,
    to_public_model_id,
    validate_reasoning_effort,
)
from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.models.models import Assistant, User
from src.api.entities_api.services import agent_memory, coding_tool
from src.api.entities_api.services.erasure_state import (
    fence_write,
    refuse_erasing,
    require_mutable_user,
)
from src.api.entities_api.services.file_search_limits import refuse_too_many_stores
from src.api.entities_api.services.mcp_tool_config import (
    merge_user_tools_preserving_managed,
)
from src.api.entities_api.services.storable_values import refuse_unstorable
from src.api.entities_api.utilities.cache_utils import get_sync_invalidator

# src/api/entities_api/services/assistants_service.py


logger = logging.getLogger(__name__)
validator = ValidationInterface()

Mode = Literal["standard", "autonomous"]
MAX_CURSOR = 512

#: What an update may never set to null: each would leave the assistant unreadable or without
#: what every Run needs. An empty list empties ``tools`` and ``users`` (a list of
#: ``vector_stores`` other than the empty one is refused: none is kept, INV-AGT-07);
#: ``description``, ``instructions``, ``meta_data``, ``tool_resources``, ``max_tokens`` (Auto)
#: and ``reasoning_effort`` (the model's default) may be null (INV-AGT-06).
NEVER_NULL = (
    "name",
    "model",
    "top_p",
    "temperature",
    "response_format",
    "max_turns",
    "agent_mode",
    "web_access",
    "deep_research",
    "engineer",
    "decision_telemetry",
    "tools",
    "users",
    "vector_stores",
)

#: What a row that holds a null for one of them is read with: an update stored such nulls before
#: they were refused.
READ_WITH = {
    "model": "",
    "top_p": 1.0,
    "temperature": 1.0,
    "response_format": "auto",
    "max_turns": 1,
}
#: Fields of the schemas of older releases of projectdavid-common that no assistant keeps and
#: that nothing sends to: refused, never accepted and dropped (INV-AGT-07).
UNKEPT_FIELDS = ("webhook_url", "webhook_secret")
#: What a caller sends that an assistant's row keeps in a column with a limit (INV-ARC-13).
LIMITED_FIELDS = (
    "id",
    "name",
    "description",
    "model",
    "instructions",
    "response_format",
    "max_tokens",
    "max_turns",
    "tools",
    "tool_resources",
    "meta_data",
)


def _refuse_unkept(values: dict) -> None:
    sent = sorted(name for name in UNKEPT_FIELDS if values.get(name))
    if sent:
        raise HTTPException(
            status_code=422,
            detail=f"Assistants have no webhooks; leave {', '.join(sent)} out.",
        )


def _taken(assistant_id: str) -> HTTPException:
    return HTTPException(
        status_code=400, detail=f"Assistant with ID '{assistant_id}' already exists"
    )


PLAYGROUND_ASSISTANT_PREFIX = "asst_playground_"

#: A user has at most one protected assistant of each kind: the one that the Playground's chat
#: uses, and the one that its coding tasks use.
PLAYGROUND_CHAT = "chat"
PLAYGROUND_CODING = "coding"
PLAYGROUND_KINDS = (PLAYGROUND_CHAT, PLAYGROUND_CODING)


def playground_assistant_id(user_id: str, kind: str = PLAYGROUND_CHAT) -> str:
    """The derived id of a user's protected assistant. The chat's is the one that it had
    before there was a second kind."""
    source = user_id if kind == PLAYGROUND_CHAT else f"{kind}\n{user_id}"
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:48]
    return f"{PLAYGROUND_ASSISTANT_PREFIX}{digest}"


def playground_assistant_ids(user_id: str) -> frozenset[str]:
    """The ids that a user's protected assistants may have, and no others."""
    return frozenset(
        playground_assistant_id(user_id, kind) for kind in PLAYGROUND_KINDS
    )


class SummaryFilters(BaseModel):
    include_playground: bool = True
    #: The protected assistant of the Playground's coding tasks is listed for who asks for it:
    #: a client from before there was one expects the chat's alone.
    include_playground_coding: bool = False
    limit: int = Field(default=50, ge=1, le=100)
    cursor: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_CURSOR,
    )
    assistant_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
    )
    name_prefix: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
    )
    model: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
    )
    mode: Mode | None = None


class AssistantSummary(BaseModel):
    id: str
    name: str
    description: str | None
    model: str | None
    created_at: int
    agent_mode: bool
    web_access: bool
    deep_research: bool
    engineer: bool
    decision_telemetry: bool
    #: Whether it has the coding tool: its tools themselves are not in a summary.
    coding: bool


class SummaryPage(BaseModel):
    items: list[AssistantSummary]
    next_cursor: str | None
    has_more: bool


def encode_cursor(created_at: int, assistant_id: str) -> str:
    payload = json.dumps(
        [1, created_at, assistant_id],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[int, str]:
    try:
        if len(cursor) > MAX_CURSOR or not re.fullmatch(
            r"[A-Za-z0-9_-]+",
            cursor,
        ):
            raise ValueError

        data = json.loads(
            base64.b64decode(
                cursor + "=" * (-len(cursor) % 4),
                altchars=b"-_",
                validate=True,
            )
        )

        if not isinstance(data, list) or len(data) != 3:
            raise ValueError

        version, ts, ident = data

        if (
            not isinstance(version, int)
            or isinstance(version, bool)
            or version != 1
            or not isinstance(ts, int)
            or isinstance(ts, bool)
            or not 0 <= ts <= 2**31 - 1
        ):
            raise ValueError

        if not isinstance(ident, str) or not 1 <= len(ident) <= 64:
            raise ValueError

        if encode_cursor(ts, ident) != cursor:
            raise ValueError

        return ts, ident

    except (ValueError, UnicodeError, binascii.Error, RecursionError):
        raise HTTPException(422, "Invalid assistant cursor") from None


def research_inventory_exclusion():
    """Presentation-only classification; never use this for access or deletion.

    Legacy supervisors were created without role metadata. Match the exact
    historical factory signature, not the worker_ prefix alone. Keep this
    compatibility clause until those records have been retired. A coding Run's
    explorers' Assistant (spec 016 T081) lives only for one call and is left out
    the same way.
    """
    metadata = Assistant.meta_data
    marked = or_(
        *(
            func.coalesce(metadata[key].as_string(), "") == "true"
            for key in (
                "is_research_ephemeral",
                "is_research_worker",
                "research_worker_calling",
                "is_coding_explorer",
            )
        )
    )
    legacy_supervisor = and_(
        func.coalesce(Assistant.name, "").regexp_match(r"^worker_[0-9a-f]{8}$"),
        func.coalesce(Assistant.description, "") == "Temp research supervisor",
        Assistant.deep_research.is_(True),
    )
    return not_(or_(marked, legacy_supervisor))


class _HasCodingTool(FunctionElement):
    """Whether a column of tools has the coding tool's entry.

    The database is asked, so that a page of summaries reads no tool's schema."""

    name = "has_coding_tool"
    type = Boolean()
    inherit_cache = True


@compiles(_HasCodingTool)
def _has_coding_tool(element, compiler, **kw):
    tools = compiler.process(element.clauses, **kw)
    return f"""COALESCE(JSON_CONTAINS({tools}, '{{"type": "coding"}}'), 0)"""


# SQLite, which is used for tests only, has no JSON_CONTAINS.
@compiles(_HasCodingTool, "sqlite")
def _has_coding_tool_in_sqlite(element, compiler, **kw):
    tools = compiler.process(element.clauses, **kw)
    return (
        f"EXISTS (SELECT 1 FROM json_each({tools}) AS tool WHERE "  # nosec B608
        f"json_extract({tools}, '$[' || tool.key || '].type') = 'coding')"
    )


def summary_query(
    user_id: str,
    filters: SummaryFilters,
    is_protected_key: bool = False,
):
    """Build a bounded, projected query without loading ORM relationships.

    The assistants that the caller owns, and no other: one without an owner is in nobody's
    inventory (INV-AGT-01).
    """
    a = Assistant.__table__

    computed = {"coding": _HasCodingTool(a.c.tool_configs).label("coding")}
    columns = [
        computed[name] if name in computed else a.c[name]
        for name in AssistantSummary.model_fields
    ]
    visibility = a.c.is_protected.is_(False)
    wanted = [
        playground_assistant_id(user_id, kind)
        for kind, asked in (
            (PLAYGROUND_CHAT, filters.include_playground),
            (PLAYGROUND_CODING, filters.include_playground_coding),
        )
        if asked
    ]
    if is_protected_key and wanted:
        visibility = or_(
            visibility,
            and_(
                a.c.is_protected.is_(True),
                a.c.owner_id == user_id,
                a.c.id.in_(wanted),
            ),
        )

    conditions = [
        a.c.deleted_at.is_(None),
        visibility,
        research_inventory_exclusion(),
    ]

    if filters.assistant_id is not None:
        conditions.append(a.c.id == filters.assistant_id)

    if filters.name_prefix is not None:
        literal = (
            filters.name_prefix.replace("/", "//").replace("%", "/%").replace("_", "/_")
        )
        conditions.append(a.c.name.like(literal + "%", escape="/"))

    if filters.model is not None:
        resolved_filter = resolve_managed_model_id(filters.model)
        if resolved_filter is not None:
            conditions.append(a.c.model.in_((filters.model, resolved_filter)))
        else:
            conditions.append(a.c.model == filters.model)

    if filters.mode is not None:
        conditions.append(a.c.agent_mode == (filters.mode == "autonomous"))

    if filters.cursor:
        ts, ident = decode_cursor(filters.cursor)
        conditions.append(
            or_(
                a.c.created_at < ts,
                and_(
                    a.c.created_at == ts,
                    a.c.id < ident,
                ),
            )
        )

    return (
        select(*columns)
        .where(a.c.owner_id == user_id, *conditions)
        .order_by(a.c.created_at.desc(), a.c.id.desc())
        .limit(filters.limit + 1)
    )


class AssistantService:
    """
    CRUD, bounded summary reads, and relationship utilities for Assistant.
    """

    RELATIONSHIP_FIELDS = {"users", "vector_stores"}

    @staticmethod
    def _extract_ids(raw_list: list[Any]) -> list[str]:
        ids: list[str] = []
        for item in raw_list or []:
            if isinstance(item, str):
                ids.append(item)
            elif isinstance(item, dict) and "id" in item:
                ids.append(item["id"])
        return ids

    def __init__(self):
        self.client = Entity()

    # ────────────────────────────────────────────────
    # Ownership guard
    # ────────────────────────────────────────────────

    @staticmethod
    def _assert_owner(db_asst: Assistant, user_id: str) -> None:
        """
        Raise unless user_id is the canonical owner of db_asst.

        A caller the assistant is not shared with gets exactly the answer for an
        id that does not exist (404 "Assistant not found"), so a read or a change
        never confirms that another tenant's assistant exists (INV-IAM-08). A user
        the assistant is shared with knows it exists and may use it, so sharing
        without ownership is told the truth (403).

        An assistant without an owner is read, changed, shared and deleted
        through the management API by nobody (INV-AGT-01): a share carries the
        use of an assistant and never becomes its ownership.
        """
        # Protected assistants are not manageable through ordinary user APIs.
        # Keep this guard separate from trusted internal execution retrieval.
        if db_asst.is_protected:
            raise HTTPException(404, "Assistant not found")

        if db_asst.owner_id is not None and db_asst.owner_id == user_id:
            return  # the owner: no association is read

        is_associated = any(u.id == user_id for u in db_asst.users)
        if is_associated:
            raise HTTPException(
                status_code=403,
                detail="You do not have permission to modify this assistant.",
            )
        raise HTTPException(404, "Assistant not found")

    # ────────────────────────────────────────────────
    # Bounded summary reads
    # ────────────────────────────────────────────────

    @staticmethod
    def list_summaries(
        db,
        user_id: str,
        filters: SummaryFilters,
        is_protected_key: bool = False,
    ) -> SummaryPage:
        """Return a bounded page of active assistants visible to this user.
        Apply ownership, filtering, and cursor pagination in SQL before
        serializing summary fields. The caller owns the database session.
        """
        rows = (
            db.execute(
                summary_query(user_id, filters, is_protected_key=is_protected_key)
            )
            .mappings()
            .all()
        )

        has_more = len(rows) > filters.limit

        items = [
            AssistantSummary.model_validate(
                {**row, "model": to_public_model_id(row.get("model"))}
            )
            for row in rows[: filters.limit]
        ]

        next_cursor = (
            encode_cursor(items[-1].created_at, items[-1].id) if has_more else None
        )

        return SummaryPage(
            items=items,
            next_cursor=next_cursor,
            has_more=has_more,
        )

    # ────────────────────────────────────────────────
    # CRUD
    # ────────────────────────────────────────────────

    def create_assistant(
        self,
        assistant: validator.AssistantCreate,
        user_id: str,
    ) -> validator.AssistantRead:
        _refuse_unkept({k: getattr(assistant, k, None) for k in UNKEPT_FIELDS})
        refuse_unstorable(Assistant, {k: getattr(assistant, k) for k in LIMITED_FIELDS})
        with SessionLocal() as db:
            fence_write(db, user_id)
            assistant_id = (
                assistant.id or UtilsInterface.IdentifierService.generate_assistant_id()
            )

            if assistant_id.startswith(PLAYGROUND_ASSISTANT_PREFIX):
                raise HTTPException(
                    status_code=400,
                    detail="Reserved assistant ID",
                )

            existing = db.query(Assistant).filter(Assistant.id == assistant_id).first()
            if existing:
                raise _taken(assistant_id)

            effective_model = (
                resolve_managed_model_id(assistant.model) or assistant.model
            )
            try:
                effective_reasoning_effort = validate_reasoning_effort(
                    effective_model, assistant.reasoning_effort
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

            refuse_too_many_stores(assistant.tool_resources)
            db_assistant = Assistant(
                id=assistant_id,
                object="assistant",
                created_at=int(time.time()),
                name=assistant.name,
                description=assistant.description,
                model=effective_model,
                instructions=assistant.instructions,
                tool_configs=assistant.tools,
                tool_resources=assistant.tool_resources,
                meta_data=assistant.meta_data,
                top_p=assistant.top_p,
                temperature=assistant.temperature,
                response_format=assistant.response_format,
                # Persist SQL NULL (Auto) whenever max_tokens is unset or None,
                # so older ORM pins carrying server_default="2048" cannot cap
                # generation behind the wallet authorization layer.
                max_tokens=(
                    null() if assistant.max_tokens is None else assistant.max_tokens
                ),
                reasoning_effort=effective_reasoning_effort,
                max_turns=assistant.max_turns,
                agent_mode=assistant.agent_mode,
                web_access=assistant.web_access,
                deep_research=assistant.deep_research,
                engineer=assistant.engineer,
                decision_telemetry=assistant.decision_telemetry,
                owner_id=user_id,
                is_protected=False,
                deleted_at=None,
            )

            db.add(db_assistant)
            try:
                db.commit()
            except IntegrityError:
                # Another request took the id since it was looked for: it is answered as one
                # that came after the other (INV-AGT-03).
                db.rollback()
                if db.get(Assistant, assistant_id) is None:
                    raise
                raise _taken(assistant_id) from None
            db.refresh(db_assistant)
            return self.map_to_read_model(db_assistant)

    def _read_playground_assistant(
        self,
        db_asst: Assistant,
        user_id: str,
    ) -> validator.AssistantRead:
        """Validate the reserved assistant identity before returning it."""
        if (
            db_asst.owner_id != user_id
            or not db_asst.is_protected
            or db_asst.deleted_at is not None
        ):
            raise HTTPException(
                status_code=409,
                detail="Playground assistant identity conflict",
            )

        return self.map_to_read_model(db_asst)

    def bootstrap_playground_assistant(
        self,
        user_id: str,
        model: str,
        kind: str = PLAYGROUND_CHAT,
    ) -> validator.AssistantRead:
        """
        Create or retrieve the single protected Playground assistant
        of this kind belonging to this Core user. It starts without
        instructions and tools: its owner's protected key gives it them.

        The reserved deterministic ID and database primary key make
        concurrent bootstrap requests converge on one record.

        This method must only be called from a trusted bootstrap path
        that derives user_id from authenticated credentials.
        """
        if not model or not model.strip():
            raise HTTPException(
                status_code=422,
                detail="A model is required",
            )
        refuse_unstorable(Assistant, {"model": model.strip()})

        assistant_id = playground_assistant_id(user_id, kind)
        coding = kind == PLAYGROUND_CODING

        with SessionLocal() as db:
            require_mutable_user(db, user_id)
            existing = db.query(Assistant).filter(Assistant.id == assistant_id).first()

            if existing is not None:
                return self._read_playground_assistant(existing, user_id)

            db_asst = Assistant(
                id=assistant_id,
                object="assistant",
                created_at=int(time.time()),
                name="Playground coding" if coding else "Playground",
                description=(
                    "Internal Playground assistant for coding tasks"
                    if coding
                    else "Internal Playground assistant"
                ),
                model=resolve_managed_model_id(model.strip()) or model.strip(),
                instructions="",
                tool_configs=[],
                tool_resources=None,
                meta_data=None,
                top_p=1.0,
                temperature=1.0,
                response_format="auto",
                # Auto, not a number. SQLAlchemy replaces a plain None with the column's
                # default (2048) on INSERT, which capped every Playground answer, and a cap
                # counts the hidden reasoning of a thinking model too: it could be spent
                # before the first word of the answer (INV-AGT-05, PI-13). An explicit SQL
                # NULL starts the assistant on Auto; the owner can still set a cap.
                max_tokens=null(),
                max_turns=1,
                agent_mode=False,
                web_access=False,
                deep_research=False,
                engineer=False,
                decision_telemetry=False,
                owner_id=user_id,
                is_protected=True,
                deleted_at=None,
            )

            db.add(db_asst)

            try:
                db.commit()
            except IntegrityError:
                db.rollback()

                # Reacquire the erasure fence after rolling back the transaction.
                require_mutable_user(db, user_id)
                # A concurrent request may have inserted the same ID.
                existing = (
                    db.query(Assistant).filter(Assistant.id == assistant_id).first()
                )

                if existing is None:
                    raise

                return self._read_playground_assistant(existing, user_id)

            db.refresh(db_asst)
            return self._read_playground_assistant(db_asst, user_id)

    def retrieve_assistant(
        self,
        assistant_id: str,
        user_id: str,
        is_protected_key: bool = False,
    ) -> validator.AssistantRead:
        """
        Fetch an assistant and enforce ownership.

        Use this for all HTTP-boundary calls where the caller must be the
        owner of the assistant. Raises 404 if the assistant does not exist,
        is soft-deleted, or is not the caller's and not shared with them (a
        foreign id answers like a missing one), and 403 if it is shared with
        the caller but not owned by them.
        """
        with SessionLocal() as db:
            db_asst = (
                db.query(Assistant)
                .filter(
                    Assistant.id == assistant_id,
                    Assistant.deleted_at.is_(None),
                )
                .first()
            )
            if not db_asst:
                raise HTTPException(
                    status_code=404,
                    detail="Assistant not found",
                )

            if db_asst.is_protected:
                if (
                    not is_protected_key
                    or db_asst.owner_id != user_id
                    or db_asst.id not in playground_assistant_ids(user_id)
                ):
                    raise HTTPException(404, "Assistant not found")
            else:
                self._assert_owner(db_asst, user_id)

            return self.map_to_read_model(db_asst)

    def retrieve_assistant_internal(
        self,
        assistant_id: str,
    ) -> validator.AssistantRead:
        """
        Fetch an assistant WITHOUT an ownership check.

        FOR INTERNAL / TRUSTED CALLERS ONLY — do not expose this through any
        HTTP router. Intended for services that operate inside the trust
        boundary (e.g. NativeExecutionService, OrchestratorCore) where
        ownership was already verified at the point the run was created.

        Raises 404 if the assistant does not exist or is soft-deleted.
        """
        with SessionLocal() as db:
            db_asst = (
                db.query(Assistant)
                .filter(
                    Assistant.id == assistant_id,
                    Assistant.deleted_at.is_(None),
                )
                .first()
            )
            if not db_asst:
                raise HTTPException(
                    status_code=404,
                    detail="Assistant not found",
                )

            return self.map_to_read_model(db_asst, public=False)

    def update_assistant(
        self,
        assistant_id: str,
        assistant_update: validator.AssistantUpdate,
        user_id: str,
        is_protected_key: bool = False,
    ) -> validator.AssistantRead:
        with SessionLocal() as db:
            named = self._extract_ids(assistant_update.model_dump().get("users"))
            fence_write(db, user_id, named)
            db_asst = (
                db.query(Assistant)
                .filter(
                    Assistant.id == assistant_id,
                    Assistant.deleted_at.is_(None),
                )
                .first()
            )
            if not db_asst:
                raise HTTPException(404, "Assistant not found")

            # The user's protected service key may configure their protected
            # Playground assistants. Ordinary API keys cannot access them.
            # Deletion remains blocked independently by _assert_owner.
            if db_asst.is_protected:
                if (
                    not is_protected_key
                    or db_asst.owner_id != user_id
                    or db_asst.id not in playground_assistant_ids(user_id)
                ):
                    raise HTTPException(404, "Assistant not found")
            else:
                self._assert_owner(db_asst, user_id)

            refuse_erasing(db, named)
            data = assistant_update.model_dump(exclude_unset=True)
            _refuse_unkept(data)
            empty = sorted(
                key for key in NEVER_NULL if key in data and data[key] is None
            )
            if empty:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"These fields cannot be null: {', '.join(empty)}. Leave a field "
                        "out to keep it; an empty list empties tools, users or "
                        "vector_stores."
                    ),
                )

            refuse_unstorable(
                Assistant, {key: data[key] for key in LIMITED_FIELDS if key in data}
            )
            refuse_too_many_stores(data.get("tool_resources"))
            for key, val in data.items():
                if key not in self.RELATIONSHIP_FIELDS and key != "tools":
                    if key == "model" and isinstance(val, str):
                        val = resolve_managed_model_id(val) or val
                    setattr(db_asst, key, val)

            if "tools" in data:
                managed_names = {
                    provider_name
                    for (provider_name,) in (
                        db.query(AssistantMcpTool.provider_name)
                        .filter(
                            AssistantMcpTool.assistant_id == assistant_id,
                            AssistantMcpTool.enabled.is_(True),
                        )
                        .all()
                    )
                }

                try:
                    db_asst.tool_configs = merge_user_tools_preserving_managed(
                        list(db_asst.tool_configs or []),
                        data["tools"],
                        managed_names,
                    )
                except ValueError as exc:
                    raise HTTPException(
                        status_code=409,
                        detail=str(exc),
                    ) from exc

            # A list is taken whole or not at all: an id that it names and that cannot be
            # taken would otherwise remove a share or a store without a word (INV-AGT-07).
            if "users" in data:
                users = (
                    db.query(User)
                    .filter(User.id.in_(self._extract_ids(data["users"])))
                    .all()
                )
                if len(users) != len(set(self._extract_ids(data["users"]))):
                    raise HTTPException(
                        422, "users names an account that does not exist"
                    )
                db_asst.users = users

            if data.get("vector_stores"):
                # No assistant keeps a list of stores (there is no link to keep it in;
                # retrieval reads tool_resources), so a list is refused and never accepted
                # and dropped (INV-AGT-07). No store is looked up: a foreign id answers like
                # an id that does not exist, and nothing of a store is read back (INV-AUT-06).
                raise HTTPException(
                    422,
                    "Assistants keep no list of vector stores; name them in "
                    "tool_resources.file_search.vector_store_ids.",
                )

            # The coding tool's rules hold for the Assistant as it will be (spec 016,
            # INV-COD-01): an update cannot leave it declared without Agent Mode.
            refusal = coding_tool.declaration_refusal(
                db_asst.tool_configs,
                agent_mode=db_asst.agent_mode,
                owner_id=user_id,
                deep_research=db_asst.deep_research,
            )
            if refusal is not None:
                raise HTTPException(status_code=422, detail=refusal)
            # So do the memory tool's (spec 020), for the tools as they will be.
            refusal = agent_memory.declaration_refusal(db_asst.tool_configs)
            if refusal is not None:
                raise HTTPException(status_code=422, detail=refusal)

            if "reasoning_effort" in data or "model" in data:
                try:
                    db_asst.reasoning_effort = validate_reasoning_effort(
                        db_asst.model, db_asst.reasoning_effort
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc

            db.commit()

            # Invalidate only after the new configuration is committed.
            try:
                cache = get_sync_invalidator()
                cache.invalidate_sync(assistant_id)
                logger.info(f"Invalidated cache for assistant {assistant_id}")
            except Exception as e:
                logger.error(f"Failed to invalidate cache: {e}")

            db.refresh(db_asst)
            return self.map_to_read_model(db_asst)

    def list_assistants_by_user(
        self,
        user_id: str,
    ) -> List[validator.AssistantRead]:
        """
        Return all active assistants belonging to user_id.

        Ownership is determined by the owner_id column (set at creation; rows
        from before it were back-filled by a migration).
        """
        with SessionLocal() as db:
            owned = (
                db.query(Assistant)
                .filter(
                    Assistant.owner_id == user_id,
                    Assistant.deleted_at.is_(None),
                    Assistant.is_protected.is_(False),
                )
                .all()
            )

            if not db.query(User.id).filter(User.id == user_id).first():
                raise HTTPException(404, "User not found")

            return [self.map_to_read_model(a) for a in owned]

    # ────────────────────────────────────────────────
    # DELETE (GDPR Compliant)
    # ────────────────────────────────────────────────

    def delete_assistant(
        self,
        assistant_id: str,
        user_id: str,
        permanent: bool = False,
    ) -> None:
        with SessionLocal() as db:
            fence_write(db, user_id)
            db_asst = db.query(Assistant).filter(Assistant.id == assistant_id).first()

            if not db_asst:
                raise HTTPException(404, "Assistant not found")

            self._assert_owner(db_asst, user_id)

            try:
                cache = get_sync_invalidator()
                cache.invalidate_sync(assistant_id)
            except Exception as e:
                logger.error(f"Failed to invalidate cache during delete: {e}")

            if permanent:
                logger.warning(f"PERMANENTLY deleting assistant {assistant_id}")
                db_asst.users = []
                db_asst.vector_stores = []
                db.delete(db_asst)
                db.commit()
            else:
                if db_asst.deleted_at is not None:
                    raise HTTPException(404, "Assistant not found")

                logger.info(f"Soft deleting assistant {assistant_id}")
                db_asst.deleted_at = int(time.time())
                db.commit()

    # ────────────────────────────────────────────────
    # ASSOCIATIONS
    # ────────────────────────────────────────────────

    def associate_assistant_with_user(
        self,
        user_id: str,
        assistant_id: str,
        actor_user_id: str,
    ) -> None:
        with SessionLocal() as db:
            fence_write(db, actor_user_id, [user_id])
            db_asst = (
                db.query(Assistant)
                .filter(
                    Assistant.id == assistant_id,
                    Assistant.deleted_at.is_(None),
                )
                .first()
            )
            if not db_asst:
                raise HTTPException(
                    status_code=404,
                    detail="Assistant not found",
                )

            # The caller's right to the assistant is decided before the target user
            # is looked up, so only an owner can learn whether a user id exists
            # (INV-IAM-08): anyone else hears about the assistant alone.
            self._assert_owner(db_asst, actor_user_id)

            user = db.query(User).filter(User.id == user_id).first()
            if not user:
                raise HTTPException(
                    status_code=404,
                    detail="User not found",
                )

            if db_asst not in user.assistants:
                refuse_erasing(db, [user_id])
                user.assistants.append(db_asst)
                db.commit()
                logger.info(f"Associated assistant {assistant_id} with user {user_id}")

    def disassociate_assistant_from_user(
        self,
        user_id: str,
        assistant_id: str,
        actor_user_id: str,
    ) -> None:
        with SessionLocal() as db:
            fence_write(db, actor_user_id, [user_id])
            db_asst = (
                db.query(Assistant)
                .filter(
                    Assistant.id == assistant_id,
                    Assistant.deleted_at.is_(None),
                )
                .first()
            )
            if not db_asst:
                raise HTTPException(
                    status_code=404,
                    detail="Assistant not found",
                )

            # Same order as associating: the assistant first, then the target user.
            self._assert_owner(db_asst, actor_user_id)

            user = db.query(User).filter(User.id == user_id).first()
            if not user:
                raise HTTPException(
                    status_code=404,
                    detail="User not found",
                )

            if db_asst in user.assistants:
                user.assistants.remove(db_asst)
                db.commit()
                logger.info(
                    f"Disassociated assistant {assistant_id} from user {user_id}"
                )

    # ────────────────────────────────────────────────
    # Mapper
    # ────────────────────────────────────────────────

    def map_to_read_model(
        self,
        db_asst: Assistant,
        *,
        public: bool = True,
    ) -> validator.AssistantRead:
        data = db_asst.__dict__.copy()
        data.pop("_sa_instance_state", None)
        for key, default in READ_WITH.items():
            if key in data and data[key] is None:
                data[key] = default
        data["tools"] = db_asst.tool_configs or []
        if public and "model" in data:
            data["model"] = to_public_model_id(data.get("model"))
        return validator.AssistantRead.model_validate(data)
