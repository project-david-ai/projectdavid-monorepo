import secrets
import time
from datetime import datetime

from passlib.context import CryptContext
from sqlalchemy import JSON, BigInteger, Boolean, Column, DateTime
from sqlalchemy import Enum as SAEnum
from sqlalchemy import (
    FetchedValue,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.ext.mutable import MutableDict
from sqlalchemy.orm import joinedload, relationship

from projectdavid_orm.enums import StatusEnum

# Register execution-lineage models on the shared declarative Base.
# This import is intentionally placed after existing model declarations.
# Required for Alembic and normal ORM metadata discovery.
from . import coding_git as _coding_git  # noqa: E402, F401
from . import execution_ledger as _execution_ledger  # noqa: E402, F401
from . import provider_keys as _provider_keys  # noqa: E402, F401
from .base import Base
from .inference_usage import InferenceUsageAttempt  # noqa: F401
from .vector_inventory import billing_transport_tables as _billing_transport_tables
from .vector_inventory import erasure_cutoffs as _erasure_cutoffs
from .vector_inventory import lifecycle_pauses as _lifecycle_pauses
from .vector_inventory import raw_receipts as _raw_receipts
from .vector_inventory import tables as _vector_inventory_tables

_vector_inventory_tables(Base.metadata)
_raw_receipts(Base.metadata)
_lifecycle_pauses(Base.metadata)
_erasure_cutoffs(Base.metadata)
_billing_transport_tables(Base.metadata)

# --- Association Tables ---

thread_participants = Table(
    "thread_participants",
    Base.metadata,
    Column(
        "thread_id",
        String(64),
        ForeignKey("threads.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "user_id",
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)

user_assistants = Table(
    "user_assistants",
    Base.metadata,
    Column(
        "user_id",
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "assistant_id",
        String(64),
        ForeignKey("assistants.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)


pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


# --- Core Models ---


class ApiKey(Base):
    __tablename__ = "api_keys"
    id = Column(Integer, primary_key=True, index=True)
    key_name = Column(String(100), nullable=True)
    hashed_key = Column(String(255), unique=True, nullable=False, index=True)
    prefix = Column(String(8), unique=True, nullable=False)
    user_id = Column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=True)
    last_used_at = Column(DateTime, nullable=True)

    is_active = Column(Boolean, default=True, nullable=False)

    is_protected = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default="0",
    )

    user = relationship("User", back_populates="api_keys")

    __table_args__ = (Index("idx_apikey_user_id_active", "user_id", "is_active"),)

    @staticmethod
    def generate_key(prefix="sk_"):
        return f"{prefix}{secrets.token_urlsafe(32)}"

    @staticmethod
    def hash_key(key: str) -> str:
        return pwd_context.hash(key)

    def verify_key(self, plain_key: str) -> bool:
        return pwd_context.verify(plain_key, self.hashed_key)


class User(Base):
    __tablename__ = "users"
    id = Column(
        String(64),
        primary_key=True,
        index=True,
        comment="Internal unique identifier for the user (e.g., user_...)",
    )
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )
    is_admin = Column(
        Boolean,
        default=False,
        nullable=False,
        server_default="0",
        comment="Flag indicating administrative privileges",
    )
    email = Column(
        String(255),
        unique=True,
        index=True,
        nullable=True,
        comment="Primary email address, potentially verified by OAuth provider",
    )
    email_verified = Column(
        Boolean,
        default=False,
        nullable=True,
        comment="Whether the email address has been verified",
    )

    full_name = Column(String(255), nullable=True, comment="User's full display name")
    given_name = Column(String(128), nullable=True, comment="First name")
    family_name = Column(String(128), nullable=True, comment="Last name")
    picture_url = Column(
        Text, nullable=True, comment="URL to the user's profile picture"
    )

    oauth_provider = Column(
        String(50),
        nullable=True,
        index=True,
        comment="Name of the OAuth provider (e.g., 'google', 'github', 'local')",
    )
    provider_user_id = Column(
        String(255),
        nullable=True,
        index=True,
        comment="The unique ID assigned by the OAuth provider",
    )

    # Relationships
    api_keys = relationship(
        "ApiKey", back_populates="user", cascade="all, delete-orphan", lazy="select"
    )

    threads = relationship(
        "Thread",
        secondary=thread_participants,
        back_populates="participants",
        lazy="select",
    )

    assistants = relationship(
        "Assistant", secondary=user_assistants, back_populates="users", lazy="select"
    )
    sandboxes = relationship(
        "Sandbox", back_populates="user", cascade="all, delete-orphan", lazy="select"
    )
    vector_stores = relationship("VectorStore", back_populates="user", lazy="select")
    files = relationship(
        "File", back_populates="user", cascade="all, delete-orphan", lazy="select"
    )
    runs = relationship("Run", back_populates="user", lazy="select")

    audit_logs = relationship("AuditLog", back_populates="user", lazy="dynamic")

    credentials = relationship(
        "Credential",
        back_populates="owner",
        cascade="all, delete-orphan",
        lazy="select",
    )

    mcp_server_registrations = relationship(
        "McpServerRegistration",
        back_populates="owner",
        cascade="all, delete-orphan",
        lazy="select",
    )

    scratchpads = relationship(
        "Scratchpad",
        back_populates="owner",
        lazy="select",
    )

    __table_args__ = (
        UniqueConstraint(
            "oauth_provider", "provider_user_id", name="uq_user_oauth_provider_id"
        ),
        Index("idx_user_email", "email"),
        Index("idx_user_is_admin", "is_admin"),
    )


# ───────────────────────────────────────────────
#  AUDIT LOGGING (GDPR & Enterprise Compliance)
# ───────────────────────────────────────────────
class AuditLog(Base):
    """
    Immutable record of system actions.
    Supports GDPR compliance by tracking deletions and administrative access.

    FK: user_id → SET NULL on user deletion.
    Audit records must survive user erasure — they are the compliance trail.
    """

    __tablename__ = "audit_logs"

    id = Column(BigInteger, primary_key=True, index=True, autoincrement=True)

    user_id = Column(
        String(64),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    action = Column(
        String(32),
        nullable=False,
        index=True,
        comment="e.g. CREATE, UPDATE, DELETE, HARD_DELETE, ERASE",
    )

    entity_type = Column(
        String(64), nullable=False, index=True, comment="e.g. Assistant, User, Thread"
    )
    entity_id = Column(String(64), nullable=False, index=True)

    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    ip_address = Column(String(45), nullable=True)

    details = Column(
        JSON, nullable=True, comment="Stores before/after state or reasoning for action"
    )

    user = relationship("User", back_populates="audit_logs")


class Thread(Base):
    __tablename__ = "threads"
    id = Column(String(64), primary_key=True, index=True)
    created_at = Column(Integer, nullable=False)
    meta_data = Column(JSON, nullable=False, default={})
    object = Column(String(64), nullable=False)
    tool_resources = Column(JSON, nullable=False, default={})
    participants = relationship(
        "User", secondary=thread_participants, back_populates="threads"
    )

    owner_id = Column(
        String(64),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="Canonical creator/owner of this thread. Used for row-level access control.",
    )
    owner = relationship("User", foreign_keys=[owner_id], lazy="select")

    scratchpad = relationship(
        "Scratchpad",
        back_populates="thread",
        uselist=False,
        cascade="all, delete-orphan",
        single_parent=True,
        lazy="select",
    )


class Scratchpad(Base):
    """Tenant-owned working-memory resource associated with one thread."""

    __tablename__ = "scratchpads"

    id = Column(String(64), primary_key=True, index=True)

    owner_id = Column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )

    thread_id = Column(
        String(64),
        ForeignKey("threads.id", ondelete="CASCADE"),
        nullable=False,
    )

    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(
        DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    meta_data = Column(
        MutableDict.as_mutable(JSON),
        nullable=False,
        default=dict,
    )

    owner = relationship(
        "User",
        back_populates="scratchpads",
        lazy="select",
    )

    thread = relationship(
        "Thread",
        back_populates="scratchpad",
        lazy="select",
    )

    __table_args__ = (
        UniqueConstraint(
            "thread_id",
            name="uq_scratchpads_thread_id",
        ),
        Index(
            "idx_scratchpads_owner_id",
            "owner_id",
        ),
    )


class Message(Base):
    __tablename__ = "messages"
    # A thread's history is read and deleted through this index (INV-CNV-12).
    __table_args__ = (Index("ix_messages_thread_sequence", "thread_id", "sequence_no"),)

    id = Column(String(64), primary_key=True, index=True)
    assistant_id = Column(String(64), index=True)
    attachments = Column(JSON, default=[])
    completed_at = Column(Integer, nullable=True)

    content = Column(Text(length=4294967295), nullable=False)
    reasoning = Column(
        Text(length=4294967295),
        nullable=True,
        comment="Stores the internal 'thinking' or reasoning tokens from the model.",
    )

    tool_calls = Column(
        JSON,
        nullable=True,
        comment="Stores the native JSON array of tool calls generated by the assistant.",
    )
    tool_call_id = Column(
        String(64),
        nullable=True,
        comment="For messages with role='tool', this links back to the specific tool_call_id.",
    )

    sequence_no = Column(
        BigInteger,
        nullable=False,
        unique=True,
        index=True,
        server_default=FetchedValue(),
        comment="Canonical monotonic persistence order for conversation messages.",
    )

    created_at = Column(Integer, nullable=False)
    incomplete_at = Column(Integer, nullable=True)
    incomplete_details = Column(JSON, nullable=True)
    meta_data = Column(JSON, nullable=False, default={})
    object = Column(String(64), nullable=False)
    role = Column(String(32), nullable=False)
    run_id = Column(String(64), nullable=True)

    tool_id = Column(String(64), nullable=True)

    status = Column(String(32), nullable=True)

    thread_id = Column(String(64), nullable=False)
    sender_id = Column(String(64), nullable=True)


class Run(Base):
    __tablename__ = "runs"

    user_id = Column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    user = relationship("User", back_populates="runs")

    id = Column(String(64), primary_key=True)
    assistant_id = Column(String(64), nullable=False)

    cancelled_at = Column(Integer, nullable=True)
    completed_at = Column(Integer, nullable=True)
    created_at = Column(Integer, default=lambda: int(time.time()))
    expires_at = Column(Integer, nullable=True)
    failed_at = Column(Integer, nullable=True)
    started_at = Column(Integer, nullable=True)

    incomplete_details = Column(String(256), nullable=True)

    instructions = Column(Text, nullable=True)
    last_error = Column(String(256), nullable=True)
    max_completion_tokens = Column(Integer, nullable=True)
    max_prompt_tokens = Column(Integer, nullable=True)
    reasoning_effort = Column(
        String(16),
        nullable=True,
        comment="Requested or snapshotted reasoning effort for supported models.",
    )

    meta_data = Column(MutableDict.as_mutable(JSON), nullable=True, default=dict)

    model = Column(String(64), nullable=True)
    object = Column(String(64), nullable=False)
    parallel_tool_calls = Column(Boolean, default=False)
    required_action = Column(String(256), nullable=True)
    response_format = Column(String(64), nullable=True)

    status = Column(SAEnum(StatusEnum), nullable=False)

    thread_id = Column(String(64), nullable=False)
    tool_choice = Column(String(64), nullable=True)

    tools = Column(JSON, nullable=True)

    current_turn = Column(
        Integer,
        default=0,
        server_default="0",
        comment="The current iteration count of the autonomous loop.",
    )
    max_turns = Column(
        Integer,
        default=1,
        server_default="1",
        comment="Snapshot of Assistant.max_turns at run creation.",
    )
    agent_mode = Column(
        String(32),
        default="standard",
        server_default="standard",
        comment="Determines execution logic: 'standard' (Level 2) or 'autonomous' (Level 3).",
    )

    truncation_strategy = Column(
        String(16),
        nullable=True,
        default="auto",
        server_default="auto",
    )

    usage = Column(JSON, nullable=True)

    # Fixed: Float not Integer — supports values like 0.7, 0.95
    temperature = Column(Float, nullable=True)
    top_p = Column(Float, nullable=True)

    tool_resources = Column(JSON, nullable=True)

    actions = relationship("Action", back_populates="run")


class Assistant(Base):
    __tablename__ = "assistants"

    id = Column(String(64), primary_key=True, index=True)
    object = Column(String(64), nullable=False)
    created_at = Column(Integer, nullable=False)

    name = Column(String(128), nullable=False)
    description = Column(String(256))
    model = Column(String(64))
    instructions = Column(Text)

    tool_configs = Column(JSON)
    meta_data = Column(JSON)

    # Fixed: Float not Integer — supports values like 0.7, 0.95
    top_p = Column(Float, nullable=True)
    temperature = Column(Float, nullable=True)

    response_format = Column(String(64))

    # Added: max_tokens — bubbles up to inference at runtime; NULL means Auto.
    max_tokens = Column(
        Integer,
        nullable=True,
        comment="Maximum tokens to generate per inference pass. NULL defers to model capacity.",
    )
    reasoning_effort = Column(
        String(16),
        nullable=True,
        comment="Default reasoning effort for supported models. NULL inherits the model default.",
    )

    tool_resources = Column(
        JSON,
        nullable=True,
        comment='Resource map keyed by tool type, e.g. {"file_search": {"vector_store_ids": ["vs_123","vs_456"]}}',
    )

    owner_id = Column(
        String(64),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment=(
            "Canonical owner of this assistant. "
            "Primary key for row-level access filtering. "
            "Separate from the many-to-many (user_assistants) which handles sharing."
        ),
    )

    is_protected = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default="0",
        comment=(
            "Internal managed assistant. "
            "Excluded from ordinary assistant management."
        ),
    )

    # --- Agentic Behavior Extensions (Level 3) ---
    max_turns = Column(
        Integer,
        default=1,
        server_default="1",
        comment="Max number of iterative loops for Level 3 agency. 1 = Standard Level 2 (ReAct).",
    )
    agent_mode = Column(
        Boolean,
        default=False,
        server_default="0",
        nullable=False,
        comment="False = Standard (Level 2), True = Autonomous (Level 3).",
    )
    web_access = Column(
        Boolean,
        default=False,
        server_default="0",
        nullable=False,
        comment="Enable live web search and browsing capabilities.",
    )
    deep_research = Column(
        Boolean,
        default=False,
        server_default="0",
        nullable=False,
        comment="Enable deep research capabilities.",
    )
    engineer = Column(
        Boolean,
        default=False,
        server_default="0",
        nullable=False,
        comment="Enable network engineering capabilities and inventory map access.",
    )
    decision_telemetry = Column(
        Boolean,
        default=False,
        server_default="0",
        nullable=False,
        comment="If True, captures detailed reasoning payloads and confidence scores.",
    )

    # --- GDPR / Lifecycle Management ---
    deleted_at = Column(
        Integer,
        nullable=True,
        default=None,
        comment="Unix timestamp of soft-deletion. If present, entity is in 'Recycle Bin'.",
    )

    # --- Relationships ---
    owner = relationship(
        "User",
        foreign_keys=[owner_id],
        lazy="select",
    )

    users = relationship(
        "User",
        secondary="user_assistants",
        back_populates="assistants",
        lazy="select",
    )

    mcp_tools = relationship(
        "AssistantMcpTool",
        back_populates="assistant",
        cascade="all, delete-orphan",
        lazy="select",
    )


class Credential(Base):
    """Tenant-owned encrypted credential material.

    Plaintext credentials are never persisted. Decryption is owned by
    the application credential service and requires deployment-supplied
    root key material.
    """

    __tablename__ = "credentials"

    id = Column(String(64), primary_key=True, index=True)

    owner_id = Column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    kind = Column(String(32), nullable=False)
    encrypted_payload = Column(Text, nullable=False)
    encryption_version = Column(
        Integer,
        nullable=False,
        default=1,
        server_default="1",
    )

    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(
        DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    owner = relationship("User", back_populates="credentials")

    mcp_server_registrations = relationship(
        "McpServerRegistration",
        back_populates="credential",
        lazy="select",
    )

    __table_args__ = (
        UniqueConstraint(
            "id",
            "owner_id",
            name="uq_credentials_id_owner",
        ),
        Index("idx_credentials_owner_kind", "owner_id", "kind"),
    )


class McpServerRegistration(Base):
    """A user-owned remote MCP server registration.

    Authentication references generic tenant-owned encrypted credentials.
    Raw credential material is never persisted on the registration itself.
    """

    __tablename__ = "mcp_server_registrations"

    id = Column(String(64), primary_key=True, index=True)

    owner_id = Column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    name = Column(String(128), nullable=False)

    url = Column(Text, nullable=False)
    normalized_url = Column(Text, nullable=False)

    identity_key = Column(
        String(64),
        nullable=False,
        comment=(
            "Stable SHA-256 identity derived from transport + normalized URL. "
            "Combined with owner_id to make registration idempotent."
        ),
    )

    transport = Column(
        String(32),
        nullable=False,
        default="streamable_http",
        server_default="streamable_http",
    )

    auth_type = Column(
        String(32),
        nullable=False,
        default="none",
        server_default="none",
    )

    credential_id = Column(
        String(64),
        ForeignKey("credentials.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    timeout_seconds = Column(Float, nullable=False, default=30.0, server_default="30")

    enabled = Column(Boolean, nullable=False, default=True, server_default="1")

    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(
        DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    owner = relationship("User", back_populates="mcp_server_registrations")

    credential = relationship(
        "Credential",
        back_populates="mcp_server_registrations",
    )

    assistant_tools = relationship(
        "AssistantMcpTool",
        back_populates="registration",
        cascade="all, delete-orphan",
        lazy="select",
    )

    __table_args__ = (
        UniqueConstraint(
            "owner_id",
            "identity_key",
            name="uq_mcp_registration_owner_identity",
        ),
        Index("idx_mcp_registration_owner_enabled", "owner_id", "enabled"),
    )


class AssistantMcpTool(Base):
    """Assistant-specific provenance for one discovered MCP tool."""

    __tablename__ = "assistant_mcp_tools"

    id = Column(String(64), primary_key=True, index=True)

    assistant_id = Column(
        String(64),
        ForeignKey("assistants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    registration_id = Column(
        String(64),
        ForeignKey("mcp_server_registrations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    remote_name = Column(String(255), nullable=False)
    canonical_id = Column(String(512), nullable=False)
    provider_name = Column(String(64), nullable=False)

    enabled = Column(Boolean, nullable=False, default=True, server_default="1")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    assistant = relationship("Assistant", back_populates="mcp_tools")
    registration = relationship(
        "McpServerRegistration",
        back_populates="assistant_tools",
    )

    __table_args__ = (
        UniqueConstraint(
            "assistant_id",
            "registration_id",
            "remote_name",
            name="uq_assistant_mcp_remote_tool",
        ),
        UniqueConstraint(
            "assistant_id",
            "provider_name",
            name="uq_assistant_mcp_provider_name",
        ),
        Index("idx_assistant_mcp_registration", "registration_id"),
    )


class Action(Base):
    __tablename__ = "actions"

    id = Column(String(64), primary_key=True, index=True)

    run_id = Column(
        String(64),
        ForeignKey("runs.id", ondelete="CASCADE"),
        nullable=True,
    )

    tool_call_id = Column(
        String(64),
        nullable=True,
        index=True,
        comment="The unique ID linking this action to a specific LLM tool request.",
    )

    tool_name = Column(
        String(64),
        nullable=True,
        comment="The name of the function/tool to be executed.",
    )

    turn_index = Column(
        Integer,
        default=0,
        nullable=True,
        comment="The iteration of the autonomous loop.",
    )

    decision_payload = Column(
        JSON,
        nullable=True,
        comment="The full structured reasoning object (reason, policy, etc) preceding the tool call.",
    )

    confidence_score = Column(
        Float,
        nullable=True,
        index=True,
        comment="Extracted confidence score (0.0-1.0) to allow fast querying of 'uncertain' agent actions.",
    )

    triggered_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=True)
    is_processed = Column(Boolean, default=False)
    processed_at = Column(DateTime, nullable=True)
    status = Column(String(64), nullable=True)
    function_args = Column(JSON, nullable=True)
    result = Column(JSON, nullable=True)

    run = relationship("Run", back_populates="actions")

    @staticmethod
    def get_full_action_query(session):
        return session.query(Action).options(joinedload(Action.run))


class Sandbox(Base):
    __tablename__ = "sandboxes"
    id = Column(String(64), primary_key=True, index=True)

    user_id = Column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    name = Column(String(128), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    status = Column(String(32), nullable=False, default="active")
    config = Column(JSON, nullable=True)
    user = relationship("User", back_populates="sandboxes")


class File(Base):
    __tablename__ = "files"
    __table_args__ = (Index("ix_files_owner_expiry", "user_id", "expires_at"),)

    id = Column(String(64), primary_key=True, index=True)
    object = Column(String(64), nullable=False, default="file")
    bytes = Column(Integer, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=True)
    filename = Column(String(256), nullable=False)
    purpose = Column(String(64), nullable=False)
    mime_type = Column(String(255))

    deleted_at = Column(
        Integer,
        nullable=True,
        default=None,
        index=True,
        comment="Unix timestamp of soft-deletion. Non-null = file is in Recycle Bin.",
    )

    user_id = Column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    user = relationship("User", back_populates="files")
    storage_locations = relationship(
        "FileStorage", back_populates="file", cascade="all, delete-orphan"
    )


class GeneratedArtifact(Base):
    """Durable association between a tool action and a canonical file.

    Run and tenant provenance are derived from the action and file. The
    registration service must verify that both belong to the authenticated
    run owner before inserting, and validate the message's run and thread
    before assigning message_id. Foreign keys alone do not enforce those
    cross-resource invariants.
    """

    __tablename__ = "generated_artifacts"

    action_id = Column(
        String(64),
        ForeignKey("actions.id", ondelete="CASCADE"),
        primary_key=True,
    )
    file_id = Column(
        String(64),
        ForeignKey("files.id", ondelete="CASCADE"),
        primary_key=True,
    )
    message_id = Column(
        String(64),
        ForeignKey("messages.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    action = relationship("Action")
    file = relationship("File")
    message = relationship("Message")

    __table_args__ = (
        Index("idx_generated_artifacts_file_id", "file_id"),
        Index("idx_generated_artifacts_message_id", "message_id"),
    )


class FileStorage(Base):
    __tablename__ = "file_storage"
    id = Column(Integer, primary_key=True, autoincrement=True)

    file_id = Column(
        String(64),
        ForeignKey("files.id", ondelete="CASCADE"),
        nullable=False,
    )
    storage_system = Column(
        String(64),
        nullable=False,
        default="samba",
        comment="Storage system type (samba, s3, etc.)",
    )
    storage_path = Column(
        String(512),
        nullable=True,
        comment="Path to file in storage system (relative to share root)",
    )
    is_primary = Column(
        Boolean,
        default=True,
        comment="Indicates if this is the primary storage location",
    )
    created_at = Column(
        DateTime,
        nullable=False,
        default=datetime.utcnow,
        comment="When this storage entry was created",
    )
    file = relationship("File", back_populates="storage_locations")
    __table_args__ = (Index("idx_file_storage_file_id", "file_id"),)


class VectorStore(Base):
    __tablename__ = "vector_stores"
    id = Column(String(64), primary_key=True, index=True)
    name = Column(String(128), nullable=False, unique=False)

    user_id = Column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    collection_name = Column(String(128), nullable=False, unique=True)
    vector_size = Column(Integer, nullable=False)
    embedding_model = Column(String(256), nullable=True)
    distance_metric = Column(String(32), nullable=False)
    created_at = Column(BigInteger, default=lambda: int(datetime.now().timestamp()))
    updated_at = Column(BigInteger, onupdate=lambda: int(datetime.now().timestamp()))
    status = Column(SAEnum(StatusEnum), nullable=False)
    config = Column(JSON, nullable=True)
    file_count = Column(Integer, default=0, nullable=False)

    deleted_at = Column(
        Integer,
        nullable=True,
        default=None,
        index=True,
        comment="Unix timestamp of soft-deletion. Non-null = store is in Recycle Bin.",
    )

    user = relationship("User", back_populates="vector_stores", lazy="select")
    files = relationship(
        "VectorStoreFile",
        back_populates="vector_store",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )


class VectorStoreFile(Base):
    __tablename__ = "vector_store_files"

    id = Column(String(64), primary_key=True, index=True)

    vector_store_id = Column(
        String(64),
        ForeignKey("vector_stores.id", ondelete="CASCADE"),
        nullable=False,
    )

    source_file_id = Column(String(64), nullable=True)

    file_name = Column(String(256), nullable=False)
    file_path = Column(String(1024), nullable=False)

    processed_at = Column(Integer, nullable=True)
    status = Column(SAEnum(StatusEnum), default=StatusEnum.queued)
    error_message = Column(Text, nullable=True)
    meta_data = Column(JSON, nullable=True)

    # Durable ingestion lifecycle
    attempt_count = Column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    ingestion_generation = Column(String(64), nullable=True)
    lease_expires_at = Column(BigInteger, nullable=True)
    next_attempt_at = Column(BigInteger, nullable=True)
    indexed_chunk_count = Column(Integer, nullable=True)

    vector_store = relationship(
        "VectorStore",
        back_populates="files",
    )

    __table_args__ = (
        UniqueConstraint(
            "vector_store_id",
            "source_file_id",
            name="uq_vsf_store_source",
        ),
        Index(
            "idx_vsf_ingestion_due",
            "status",
            "next_attempt_at",
        ),
        Index(
            "idx_vsf_ingestion_lease",
            "status",
            "lease_expires_at",
        ),
    )


# ---------------------------------------------------------------------------
# Training API Models
# ---------------------------------------------------------------------------
class Dataset(Base):
    __tablename__ = "datasets"
    id = Column(String(64), primary_key=True, index=True)
    user_id = Column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name = Column(String(128), nullable=False)
    description = Column(Text, nullable=True)
    format = Column(String(32), nullable=False)
    file_id = Column(String(64), nullable=False, index=True)
    storage_path = Column(String(512), nullable=True)
    train_samples = Column(Integer, nullable=True)
    eval_samples = Column(Integer, nullable=True)
    config = Column(JSON, nullable=True)
    status = Column(SAEnum(StatusEnum), nullable=False, default=StatusEnum.pending)

    created_at = Column(BigInteger, default=lambda: int(time.time()), nullable=False)
    updated_at = Column(
        BigInteger,
        default=lambda: int(time.time()),
        onupdate=lambda: int(time.time()),
        nullable=False,
    )
    deleted_at = Column(Integer, nullable=True, default=None, index=True)

    training_jobs = relationship(
        "TrainingJob", back_populates="dataset", lazy="dynamic"
    )


class TrainingJob(Base):
    __tablename__ = "training_jobs"
    id = Column(String(64), primary_key=True, index=True)
    user_id = Column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    dataset_id = Column(
        String(64),
        ForeignKey("datasets.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    base_model = Column(String(256), nullable=False)
    framework = Column(String(32), nullable=False, default="axolotl")
    config = Column(JSON, nullable=True)
    status = Column(SAEnum(StatusEnum), nullable=False, default=StatusEnum.queued)

    created_at = Column(BigInteger, default=lambda: int(time.time()), nullable=False)
    updated_at = Column(
        BigInteger,
        default=lambda: int(time.time()),
        onupdate=lambda: int(time.time()),
        nullable=False,
    )
    deleted_at = Column(Integer, nullable=True, default=None, index=True)

    started_at = Column(BigInteger, nullable=True)
    completed_at = Column(BigInteger, nullable=True)
    failed_at = Column(BigInteger, nullable=True)
    cancelled_at = Column(BigInteger, nullable=True)
    last_error = Column(Text, nullable=True)
    metrics = Column(JSON, nullable=True)
    output_path = Column(String(512), nullable=True)

    node_id = Column(
        String(64), ForeignKey("compute_nodes.id", ondelete="SET NULL"), nullable=True
    )

    dataset = relationship("Dataset", back_populates="training_jobs", lazy="select")
    fine_tuned_model = relationship(
        "FineTunedModel", back_populates="training_job", uselist=False, lazy="select"
    )
    node = relationship("ComputeNode", back_populates="training_jobs")

    __table_args__ = (
        Index("idx_trainingjob_user_id", "user_id"),
        Index("idx_trainingjob_status", "status"),
    )


class FineTunedModel(Base):
    __tablename__ = "fine_tuned_models"
    id = Column(String(64), primary_key=True, index=True)
    user_id = Column(
        String(64),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    training_job_id = Column(
        String(64),
        ForeignKey("training_jobs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    name = Column(String(128), nullable=False)
    description = Column(Text, nullable=True)
    base_model = Column(String(256), nullable=False)
    hf_repo = Column(String(256), nullable=True)
    storage_path = Column(String(512), nullable=True)
    is_active = Column(Boolean, default=False, nullable=False)
    vllm_model_id = Column(String(256), nullable=True)
    status = Column(SAEnum(StatusEnum), nullable=False, default=StatusEnum.processing)

    created_at = Column(BigInteger, default=lambda: int(time.time()), nullable=False)
    updated_at = Column(
        BigInteger,
        default=lambda: int(time.time()),
        onupdate=lambda: int(time.time()),
        nullable=False,
    )
    deleted_at = Column(Integer, nullable=True, default=None, index=True)

    node_id = Column(
        String(64), ForeignKey("compute_nodes.id", ondelete="SET NULL"), nullable=True
    )

    training_job = relationship(
        "TrainingJob", back_populates="fine_tuned_model", lazy="select"
    )
    node = relationship("ComputeNode", back_populates="active_models")


# ---------------------------------------------------------------------------
# Cluster & Resource Management (Legacy — Phase 5 will drop these)
# ---------------------------------------------------------------------------
class ComputeNode(Base):
    """
    Phase 4 status: LEGACY.
    Node registration and heartbeat are now handled by Ray natively.
    Retained for FK compatibility with TrainingJob and FineTunedModel.
    Will be dropped in Phase 5 cleanup.
    """

    __tablename__ = "compute_nodes"
    id = Column(String(64), primary_key=True, index=True)
    hostname = Column(String(128), nullable=False)
    ip_address = Column(String(45), nullable=True)
    gpu_model = Column(String(128))
    total_vram_gb = Column(Float)
    current_vram_usage_gb = Column(Float, default=0.0)
    status = Column(SAEnum(StatusEnum), default=StatusEnum.active)
    last_heartbeat = Column(BigInteger, default=lambda: int(time.time()))

    allocations = relationship(
        "GPUAllocation", back_populates="node", cascade="all, delete-orphan"
    )
    training_jobs = relationship("TrainingJob", back_populates="node")
    active_models = relationship("FineTunedModel", back_populates="node")


class GPUAllocation(Base):
    """
    Phase 4 status: LEGACY.
    VRAM reservation is now handled by Ray resource scheduling.
    Retained for schema compatibility. Will be dropped in Phase 5.
    """

    __tablename__ = "gpu_allocations"
    id = Column(Integer, primary_key=True, autoincrement=True)
    node_id = Column(String(64), ForeignKey("compute_nodes.id", ondelete="CASCADE"))
    job_id = Column(
        String(64), ForeignKey("training_jobs.id", ondelete="CASCADE"), nullable=True
    )
    model_id = Column(
        String(64),
        ForeignKey("fine_tuned_models.id", ondelete="CASCADE"),
        nullable=True,
    )
    vram_reserved_gb = Column(Float, nullable=False)
    created_at = Column(BigInteger, default=lambda: int(time.time()))

    node = relationship("ComputeNode", back_populates="allocations")


# ---------------------------------------------------------------------------
# Model Catalog & Live Deployments
# ---------------------------------------------------------------------------
class BaseModel(Base):
    __tablename__ = "base_models"
    id = Column(String(128), primary_key=True, index=True)
    name = Column(String(128), nullable=False)
    family = Column(String(64))
    parameter_count = Column(String(32))
    is_multimodal = Column(Boolean, default=False)
    created_at = Column(BigInteger, default=lambda: int(time.time()))
    endpoint = Column(
        String(256),
        nullable=True,
        comment="HuggingFace model path or custom inference endpoint identifier.",
    )


class InferenceDeployment(Base):
    """
    Tracks a live vLLM deployment on Ray Serve.

    Hyperparams stored here override environment-level defaults at deploy time.
    The reconciler reads these fields and passes them directly to vLLM engine args.
    None values fall back to the VLLM_DEFAULT_* env vars in inference_worker.py.

    Vision kwargs resolution priority:
      1. mm_processor_kwargs DB column  — set via activation API
      2. _VISION_FAMILY_CONFIGS registry — inference_worker.py family defaults
      3. vLLM built-in defaults         — no kwargs injected for unknown families
    """

    __tablename__ = "inference_deployments"

    # --- Identity ---
    id = Column(String(64), primary_key=True, index=True)
    node_id = Column(String(128), nullable=True)
    internal_hostname = Column(String(128), nullable=True)

    # --- Foreign Keys ---
    base_model_id = Column(String(128), ForeignKey("base_models.id"))
    fine_tuned_model_id = Column(
        String(64), ForeignKey("fine_tuned_models.id"), nullable=True
    )

    # --- Deployment State ---
    port = Column(Integer, default=8000)
    status = Column(SAEnum(StatusEnum), default=StatusEnum.active)
    current_throughput = Column(Float, default=0.0)
    last_seen = Column(BigInteger, default=lambda: int(time.time()))

    # --- Parallelism ---
    tensor_parallel_size = Column(
        Integer,
        nullable=False,
        default=1,
        comment="Number of GPUs for tensor parallelism. 1 = single GPU.",
    )

    # --- Memory & Context ---
    gpu_memory_utilization = Column(
        Float,
        nullable=True,
        default=None,
        comment=(
            "Fraction of GPU VRAM vLLM may allocate. "
            "None = fall back to VLLM_DEFAULT_GPU_MEM_UTIL."
        ),
    )

    max_model_len = Column(
        Integer,
        nullable=True,
        default=None,
        comment="Max sequence length in tokens. Overrides VLLM_DEFAULT_MAX_MODEL_LEN. None = env default.",
    )
    max_num_seqs = Column(
        Integer,
        nullable=True,
        default=None,
        comment="Max concurrent sequences. Critical for vision — each image eats slots. None = vLLM default.",
    )

    # --- Quantization & Precision ---
    quantization = Column(
        String(32),
        nullable=True,
        default=None,
        comment="Quantization scheme: 'awq', 'awq_marlin', 'gptq', 'bitsandbytes', or None for full precision.",
    )
    dtype = Column(
        String(16),
        nullable=True,
        default=None,
        comment="Compute dtype: 'float16', 'bfloat16', 'auto', or None to let vLLM decide.",
    )

    # --- Runtime Behaviour ---
    enforce_eager = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default="0",
        comment="Disable CUDA graphs. Slower but useful for debugging OOM crashes.",
    )

    # --- Multimodal Limits ---
    limit_mm_per_prompt = Column(
        JSON,
        nullable=True,
        default=None,
        comment='Per-modality token cap per request. e.g. {"image": 2, "video": 0}. None = family registry default.',
    )
    mm_processor_kwargs = Column(
        JSON,
        nullable=True,
        default=None,
        comment=(
            "Processor-level kwargs passed to vLLM multimodal processor at engine init. "
            "Overrides family registry defaults (_VISION_FAMILY_CONFIGS) when set. "
            'Examples: {"min_pixels": 784, "max_pixels": 50176} for Qwen2.5-VL, '
            '{"num_crops": 4} for Phi-3.5-Vision. '
            "None = fall back to inference_worker.py family registry defaults."
        ),
    )

    # --- Relationships (always last) ---
    base_model = relationship("BaseModel")
    fine_tuned_model = relationship("FineTunedModel")


class AccountErasure(Base):
    """Durable account-erasure state and completion receipt.

    Independent of the User lifecycle so that confirmed erasure remains
    verifiable after the corresponding user record has been removed.

    The subject hash is pseudonymous reconciliation evidence.
    It must not be treated as anonymous data.
    """

    __tablename__ = "account_erasures"

    subject_hash = Column(String(64), primary_key=True)

    state = Column(String(24), nullable=False)

    created_at = Column(BigInteger, nullable=False)

    completed_at = Column(BigInteger, nullable=True)

    __table_args__ = {"mysql_engine": "InnoDB"}
