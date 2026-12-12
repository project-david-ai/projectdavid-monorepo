from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class UserBase(BaseModel):
    id: str
    name: str
    model_config = ConfigDict(from_attributes=True)


class UserCreate(BaseModel):
    name: Optional[str] = "Anonymous User"


class UserRead(UserBase):
    pass


class UserUpdate(BaseModel):
    """The fields of ``PUT /v1/users/{user_id}`` (INV-IAM-07, INV-IAM-09).

    Every field is a ``User`` column, so an accepted update is stored, and each length is the
    width of its column, so a value that could not be stored is refused. A field that is not
    listed here (``name``, ``is_admin`` and so on) answers 422 instead of being dropped.
    """

    model_config = ConfigDict(extra="forbid")

    full_name: Optional[str] = Field(default=None, max_length=255)
    given_name: Optional[str] = Field(default=None, max_length=128)
    family_name: Optional[str] = Field(default=None, max_length=128)
    picture_url: Optional[str] = Field(default=None, max_length=2048)
    email: Optional[str] = Field(default=None, max_length=255)
    email_verified: Optional[bool] = None


# The sign-in flows link an external identity to the account that holds its verified email, so
# the address and its verification identify the account: only an administrator changes them.
ADMIN_ONLY_USER_FIELDS = frozenset({"email", "email_verified"})


class ThreadCreate(BaseModel):
    participant_ids: List[str]
    metadata: Optional[Dict[str, Any]] = {}


class ThreadRead(BaseModel):
    id: str
    created_at: int
    metadata: Dict[str, Any]
    object: str
    tool_resources: Dict[str, Any]
    model_config = ConfigDict(from_attributes=True)


class ThreadParticipant(UserBase):
    pass


class ThreadReadDetailed(ThreadRead):
    participants: List[UserBase]


class Content(BaseModel):
    text: Dict[str, Any]
    type: str


class MessageCreate(BaseModel):
    content: List[Content]
    role: str
    thread_id: str
    msg_metadata: Optional[Dict[str, Any]] = {}


class MessageRead(BaseModel):
    id: str
    assistant_id: Optional[str]
    attachments: List[Any]
    completed_at: Optional[int]
    content: List[Content]
    created_at: int
    incomplete_at: Optional[int]
    incomplete_details: Optional[Dict[str, Any]]
    msg_metadata: Dict[str, Any]
    object: str
    role: str
    run_id: Optional[str]
    status: Optional[str]
    thread_id: str
    model_config = ConfigDict(from_attributes=True)


class CodeExecutionError(BaseModel):
    code: str
    message: str


class CodeExecutionResult(BaseModel):
    result: Optional[Dict[str, Any]] = None
    error: Optional[CodeExecutionError] = None
