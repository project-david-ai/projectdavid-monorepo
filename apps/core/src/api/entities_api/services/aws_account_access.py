"""The way into an owner's own AWS account (spec 009, User Story 7; INV-TOL-18, INV-TOL-19).

AWS runs an MCP server. Its documentation tools answer anybody; its other tools act in an AWS
account, with the rights of whoever signed the request. An owner opens their account with a role
that they make there. It trusts the identity of this deployment on one condition: the owner's id
comes with the request (AWS calls it the external ID), so that nobody else here can use the role.
Core keeps the role's name and no key. A connection takes the role for a quarter of an hour, and
can only read with it, whatever the role itself allows.

Off until the operator names the deployment's identity in ``MCP_AWS_PRINCIPAL_ARN``.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import os
import re
import secrets
import string
from collections.abc import AsyncGenerator, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import boto3
import httpx2
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.config import Config
from botocore.credentials import Credentials
from botocore.exceptions import BotoCoreError, ClientError

from src.api.entities_api.orchestration.mcp_outbound_transport import note

logger = logging.getLogger(__name__)

#: The role or user whose credentials Core runs with: what an owner's role has to trust.
PRINCIPAL_SETTING = "MCP_AWS_PRINCIPAL_ARN"
#: The kind of the encrypted credential in which a registration keeps its role.
KIND = "aws_role"
#: AWS's own list of what only reads. As a session policy it leaves a session no other right.
READ_ONLY = "arn:aws:iam::aws:policy/ReadOnlyAccess"
#: The shortest session that AWS gives, and how long before its end a connection takes the next.
SESSION_SECONDS = 900
RENEWED_BEFORE = timedelta(minutes=5)
#: AWS is asked on threads of its own: where it is slow, only other roles wait.
_ASKING = ThreadPoolExecutor(max_workers=4, thread_name_prefix="aws-role")
#: Seconds that a call waits for the next session while the last one still does.
MOMENT = 1.0

_SERVER = re.compile(r"https://aws-mcp\.([a-z]{2}(?:-[a-z]+)+-\d)\.api\.aws/mcp")
_IDENTITY = re.compile(
    r"arn:aws:iam::(\d{12}):(role|user)/(?:[\w+=,.@-]+/)*([\w+=,.@-]+)", re.ASCII
)

#: Why a role is not used, for its owner and for the model. None names an account or a role.
TEXTS = {
    "off": "This deployment does not connect AWS accounts",
    "not_aws": "Only AWS's own MCP server, registered without a token, takes a role",
    "none": "AWS's MCP server asks for a role of an AWS account: the owner of this agent has to "
    "connect one",
    "not_a_role": "This is not the ARN of a role in an AWS account",
    "refused": "AWS did not let the platform take the role: it is gone, or it does not trust "
    "this deployment with your external ID",
    "open": "The role can be taken without your external ID: its trust policy has to ask for it",
    "gone": "The AWS role of this server was taken back, or cannot be read",
    "unavailable": "AWS could not be asked for the role",
}


class AwsAccessRefused(RuntimeError):
    """A role that is not used: ``code`` says why, and the text is one of ``TEXTS``."""

    def __init__(self, code: str) -> None:
        super().__init__(TEXTS[code])
        self.code = code


@dataclass(frozen=True)
class RoleSession:
    """What AWS gave for a role, and until when."""

    credentials: Credentials
    ends: datetime

    def ends_within(self, time: timedelta) -> bool:
        return datetime.now(timezone.utc) + time >= self.ends


def is_aws_server(url: str) -> bool:
    return _SERVER.fullmatch(url) is not None


def _sts() -> Any:
    # A session of its own: boto3's shared one is not made for several threads.
    return boto3.session.Session().client(
        "sts",
        region_name=os.getenv("AWS_REGION") or "us-east-1",
        config=Config(
            connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 2}
        ),
    )


#: The identities that AWS confirmed to this process.
_confirmed: set[str] = set()


def principal() -> str | None:
    """The identity that owners' roles have to trust, or None where no account is connected.

    AWS is asked once whether Core runs with it: owners who trusted a mistyped one would open
    their accounts to a stranger. Until it has answered, that is ``unavailable``.
    """
    named = os.getenv(PRINCIPAL_SETTING, "").strip()
    if not named or named in _confirmed:
        return named or None
    identity = _IDENTITY.fullmatch(named)
    own = ""
    if identity:
        try:
            own = _sts().get_caller_identity()["Arn"]
        except (BotoCoreError, ClientError) as exc:
            logger.error("AWS did not say who Core runs as (%s).", type(exc).__name__)
            raise AwsAccessRefused("unavailable") from None
        account, kind, name = identity.groups()
        if kind == "role" and own.startswith(
            f"arn:aws:sts::{account}:assumed-role/{name}/"
        ):
            own = named
    if own != named:
        logger.error(
            "No AWS account is connected: Core does not run with the identity that %s names.",
            PRINCIPAL_SETTING,
        )
        return None
    _confirmed.add(named)
    return named


def trust_policy(trusted: str, owner_id: str) -> dict[str, Any]:
    """The trust policy that makes a role its owner's: nobody else's request can take it."""
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"AWS": trusted},
                "Action": "sts:AssumeRole",
                "Condition": {"StringEquals": {"sts:ExternalId": owner_id}},
            }
        ],
    }


def _failure(exc: BotoCoreError | ClientError) -> str:
    """AWS's word for its refusal, or the kind of a fault on the way to AWS."""
    error = getattr(exc, "response", {}).get("Error", {})
    return error.get("Code") or type(exc).__name__


def take(role_arn: str, external_id: str) -> RoleSession:
    """A session with the role that can only read."""
    if principal() is None:
        raise AwsAccessRefused("off")
    role = _IDENTITY.fullmatch(role_arn)
    if role is None or role[2] != "role":
        raise AwsAccessRefused("not_a_role")
    try:
        given = _sts().assume_role(
            RoleArn=role_arn,
            RoleSessionName="projectdavid",
            ExternalId=external_id,
            DurationSeconds=SESSION_SECONDS,
            PolicyArns=[{"arn": READ_ONLY}],
        )["Credentials"]
    except (BotoCoreError, ClientError) as exc:
        if _failure(exc) == "AccessDenied":
            raise AwsAccessRefused("refused") from None
        logger.error("AWS gave no session for a role (%s).", _failure(exc))
        raise AwsAccessRefused("unavailable") from None
    return RoleSession(
        Credentials(
            given["AccessKeyId"], given["SecretAccessKey"], given["SessionToken"]
        ),
        given["Expiration"],
    )


def _strangers(owner_id: str) -> tuple[str, str]:
    """Two external IDs that are not the owner's: one that only begins like it, and one that is
    made like it, as every other owner's id is."""
    kind = owner_id[: owner_id.rfind("_") + 1]
    letters = string.ascii_letters + string.digits
    other = "".join(secrets.choice(letters) for _ in owner_id[len(kind) :])
    return owner_id + secrets.token_hex(16), kind + other


def check(role_arn: str, owner_id: str) -> None:
    """Refuse a role that is not kept for this owner: AWS has to refuse any other external ID."""
    for stranger in _strangers(owner_id):
        try:
            take(role_arn, stranger)
        except AwsAccessRefused as refused:
            if refused.code != "refused":
                raise
        else:
            raise AwsAccessRefused("open")
    take(role_arn, owner_id)


class RoleSigner(httpx2.Auth):
    """Signs each request of one connection with its owner's role (AWS Signature Version 4)."""

    def __init__(self, url: str, take_role: Callable[[], RoleSession]) -> None:
        server = _SERVER.fullmatch(url)
        if server is None:
            raise AwsAccessRefused("not_aws")
        self._region = server[1]
        self._take_role = take_role
        self._session: RoleSession | None = None
        self._asking: asyncio.Future[RoleSession] | None = None

    def _ask(self) -> asyncio.Future[RoleSession]:
        """Ask AWS for the next session, once at a time."""
        if self._asking is None:
            context = contextvars.copy_context()
            self._asking = asyncio.get_running_loop().run_in_executor(
                _ASKING, context.run, self._take_role
            )
            self._asking.add_done_callback(self._answered)
        return self._asking

    def _answered(self, asked: asyncio.Future[RoleSession]) -> None:
        self._asking = None
        if not asked.cancelled() and asked.exception() is None:
            self._session = asked.result()

    async def _renew(self) -> None:
        """Take the role for the next session. Where AWS is slow or cannot be asked, the last one
        is used until a minute before its end."""
        last, asked = self._session, self._ask()
        usable = last is not None and not last.ends_within(timedelta(minutes=1))
        await asyncio.wait({asked}, timeout=MOMENT if usable else None)
        if not asked.done():
            return
        try:
            asked.result()
        except AwsAccessRefused as refused:
            if refused.code == "unavailable" and usable:
                return
            note(TEXTS[refused.code])
            raise

    async def async_auth_flow(
        self, request: httpx2.Request
    ) -> AsyncGenerator[httpx2.Request, httpx2.Response]:
        if self._session is None or self._session.ends_within(RENEWED_BEFORE):
            await self._renew()
        credentials = self._session.credentials
        # Signed are the host, the type of the body and what the signature adds. The transport
        # still changes other headers, and a signature over those would not hold.
        content_type = request.headers.get("content-type")
        signed = AWSRequest(
            method=request.method,
            url=str(request.url),
            data=await request.aread(),
            headers={"content-type": content_type} if content_type else {},
        )
        SigV4Auth(credentials, "aws-mcp", self._region).add_auth(signed)
        request.headers.update(dict(signed.headers.items()))
        yield request
