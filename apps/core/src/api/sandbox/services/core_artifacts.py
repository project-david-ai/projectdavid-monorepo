"""Server-to-server sandbox admission and owner-scoped artifact upload."""

import hashlib
import hmac
import mimetypes
import os
import ssl
import stat
import tempfile
from dataclasses import dataclass, field
from functools import lru_cache

import httpx
from sandbox.services.coding.billing import BillingUnavailable, NoCredit
from sandbox.services.coding.egress import SOCKET_NAME as EGRESS_SOCKET
from sandbox.services.coding.git import admission_git


@lru_cache(maxsize=1)
def _trust_store() -> ssl.SSLContext:
    """What httpx would read again for every client, 30 to 50 milliseconds each time: Core is
    asked once for every coding call, and by a client of its own."""
    return httpx.create_ssl_context(trust_env=False)


def own_key() -> str | None:
    """What this service presents to the API: its own key, or the administrator's where the
    container holds no other (spec 013 T027, INV-SBX-17).
    """
    return os.getenv("SANDBOX_SERVICE_KEY") or os.getenv("ADMIN_API_KEY") or None


#: The digests of the keys that the API confirmed as ones it sends this service.
_confirmed: set[bytes] = set()


async def from_the_api(presented: str) -> bool:
    """Whether ``presented`` is a key that the API sends this service. A container whose
    compose file is older holds the administrator's key only and cannot know the key of its
    own that the API may have been given, so it asks the API about it and remembers a yes.
    """
    if not presented:
        return False
    held = (os.getenv("SANDBOX_SERVICE_KEY"), os.getenv("ADMIN_API_KEY"))
    if any(
        own and hmac.compare_digest(own.encode(), presented.encode()) for own in held
    ):
        return True
    digest = hashlib.sha256(presented.encode()).digest()
    if digest in _confirmed:
        return True
    try:
        async with _connection() as client:
            response = await client.post(
                "/v1/internal/sandbox/caller", json={"key": presented}
            )
            response.raise_for_status()
            if response.json().get("confirmed") is not True:
                return False
    except Exception:  # no answer is a refusal
        return False
    _confirmed.add(digest)
    return True


def _connection():
    key = own_key()
    if not key:
        raise RuntimeError(
            "Sandbox service credentials unavailable: set SANDBOX_SERVICE_KEY."
        )
    base = os.getenv("SANDBOX_API_BASE_URL", "http://fastapi_cosmic_catalyst:9000")
    return httpx.AsyncClient(
        base_url=base.rstrip("/"),
        headers={"X-API-Key": key},
        timeout=httpx.Timeout(60, connect=5),
        verify=_trust_store(),
        follow_redirects=False,
        trust_env=False,
    )


def _ensure_directory(path: str) -> None:
    os.makedirs(path, mode=0o700, exist_ok=True)
    if not stat.S_ISDIR(os.lstat(path).st_mode):
        raise RuntimeError("Unexpected workspace path type.")


def create_workspace(base_dir: str, owner_id: str, *, run_id: str | None = None) -> str:
    """Keep new execution files under an account-specific, non-user-controlled path."""
    if not owner_id:
        raise RuntimeError("Sandbox workspace owner is required.")
    owner_hash = hashlib.sha256(owner_id.encode("utf-8")).hexdigest()
    account_dir = os.path.join(base_dir, owner_hash)
    _ensure_directory(base_dir)
    _ensure_directory(account_dir)
    if run_id is None:
        return tempfile.mkdtemp(prefix="execution-", dir=account_dir)
    if not isinstance(run_id, str) or not run_id:
        raise RuntimeError("Sandbox workspace Run is required.")
    run_dir = os.path.join(
        account_dir, "run-" + hashlib.sha256(run_id.encode("utf-8")).hexdigest()
    )
    _ensure_directory(run_dir)
    workspace = os.path.join(run_dir, "files")
    _ensure_directory(workspace)
    os.utime(run_dir, None, follow_symlinks=False)
    return workspace


@dataclass(frozen=True)
class SandboxAdmission:
    owner_id: str
    artifact_upload_token: str | None = field(default=None, repr=False)
    run_id: str | None = None


async def admit_session_context(
    token: str, *, mode: str, room=None, role="executor"
) -> SandboxAdmission:
    async with _connection() as client:
        response = await client.post(
            "/v1/internal/sandbox/admission",
            json={"token": token, "mode": mode, "room": room, "role": role},
        )
        response.raise_for_status()
        result = response.json()
        owner = result["owner_id"]
        if not isinstance(owner, str) or not owner:
            raise RuntimeError("Sandbox admission did not return an owner.")
        upload_token = result.get("artifact_upload_token")
        if "artifact_upload_token" in result and (
            mode != "execute" or not isinstance(upload_token, str) or not upload_token
        ):
            raise RuntimeError("Invalid execution artifact capability.")
        run_id = result.get("run_id")
        if run_id is not None and (
            mode != "execute" or not isinstance(run_id, str) or not run_id
        ):
            raise RuntimeError("Invalid sandbox admission Run.")
        if upload_token is not None and run_id is None:
            raise RuntimeError("Execution artifact capability requires a Run.")
        return SandboxAdmission(
            owner_id=owner, artifact_upload_token=upload_token, run_id=run_id
        )


async def admit_session(token: str, *, mode: str, room=None, role="executor") -> str:
    admission = await admit_session_context(token, mode=mode, room=room, role=role)
    return admission.owner_id


async def upload_artifact(
    owner_id: str, filename: str, path: str, *, upload_token: str | None = None
) -> dict:
    if not owner_id:
        raise RuntimeError("Sandbox artifact owner is required.")
    # Avoid following an artifact symlink outside the execution directory.
    fd = os.open(
        path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    )
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Sandbox artifact is not a regular file.")
        async with _connection() as client:
            endpoint = "/v1/internal/sandbox/artifacts"
            data = {"owner_id": owner_id}
            if upload_token is not None:
                if not isinstance(upload_token, str) or not upload_token:
                    raise ValueError("Invalid execution artifact capability.")
                endpoint = "/v1/internal/sandbox/execution-artifacts"
                data = {"upload_token": upload_token}
            response = await client.post(
                endpoint,
                data=data,
                files={
                    "file": (
                        filename,
                        stream,
                        mimetypes.guess_type(filename)[0] or "application/octet-stream",
                    )
                },
            )
            response.raise_for_status()
            return response.json()


async def verify_pending_erasure(owner_id: str) -> None:
    async with _connection() as client:
        response = await client.post(
            "/v1/internal/sandbox/erasure-pending", json={"owner_id": owner_id}
        )
        response.raise_for_status()
        ack = response.json()
        if (
            not isinstance(ack, dict)
            or ack.get("owner_id") != owner_id
            or ack.get("pending") is not True
        ):
            raise RuntimeError("Pending erasure not confirmed.")


@dataclass(frozen=True)
class CodingRefusal:
    """Core refused a coding call. ``close`` names the sessions it ends, if any."""

    run_id: str | None = None
    attempt_id: str | None = None
    reason: str | None = None


#: The values Core's admission of a coding call must answer, and nothing from the caller.
CODING_ADMISSION_FIELDS = (
    "owner_id",
    "thread_id",
    "run_id",
    "attempt_id",
    "action_id",
    "mode",
    "environment",
)
CODING_CLOSE_REASONS = frozenset(
    {"run_ended", "attempt_superseded", "cancelled", "erasure"}
)


async def admit_coding_call(token: str, *, calls: int = 1) -> dict | CodingRefusal:
    """Core's answer for one coding call, or for ``calls`` of them that run at the same time
    (spec 016, contracts/workspace-session.md, 4)."""
    async with _connection() as client:
        response = await client.post(
            "/v1/internal/sandbox/admission",
            # This service holds a billed session's time before it starts it (spec 016).
            json={"token": token, "mode": "coding", "holds_session_time": True},
        )
    if response.status_code == 409:
        try:
            close = response.json().get("close") or {}
        except ValueError:
            close = {}
        reason = close.get("reason")
        run_id, attempt_id = close.get("run_id"), close.get("attempt_id")
        if (
            reason in CODING_CLOSE_REASONS
            and isinstance(run_id, str)
            and run_id
            and (attempt_id is None or isinstance(attempt_id, str))
        ):
            return CodingRefusal(run_id=run_id, attempt_id=attempt_id, reason=reason)
        return CodingRefusal()
    if response.status_code != 200:
        return CodingRefusal()
    result = response.json()
    if not isinstance(result, dict) or result.get("mode") not in ("plan", "build"):
        raise RuntimeError("Invalid coding admission.")
    actions: tuple[str, ...] = ()
    if calls > 1:
        # One Action for each call: a token for one call admits no more, nor the reverse.
        named = result.get("action_ids")
        if (
            not isinstance(named, list)
            or len(named) != calls
            or not all(isinstance(action, str) and action for action in named)
        ):
            raise RuntimeError("Invalid coding admission.")
        actions = tuple(named)
        result["action_id"] = actions[0]
    for name in CODING_ADMISSION_FIELDS:
        if not isinstance(result.get(name), str) or not result[name]:
            raise RuntimeError("Invalid coding admission.")
    answer = {name: result[name] for name in CODING_ADMISSION_FIELDS}
    if actions:
        answer["action_ids"] = actions
    answer.update(_egress_policy(result.get("egress")))
    # The session's GitPolicy (phase 2c): names and a socket, never a token.
    answer.update(admission_git(result.get("git")))
    explorer = result.get("explorer")
    if explorer is not None:
        # An explorer of another Run (T081): plan mode only, its own session on that Run's
        # workspace, no network and no git, whatever else the answer says.
        parent = explorer.get("parent_run_id") if isinstance(explorer, dict) else None
        if (
            not isinstance(parent, str)
            or not 0 < len(parent) <= 64
            or not parent.isprintable()
            or answer["mode"] != "plan"
        ):
            raise RuntimeError("Invalid coding admission.")
        answer = {
            key: value
            for key, value in answer.items()
            if key != "egress_socket" and not key.startswith("git_")
        }
        answer.update(parent_run_id=parent, network="none", hosts=(), git="none")
    return answer


def _egress_policy(value: object) -> dict:
    """The session's EgressPolicy from Core's answer (phase 2b): ``allowlist`` with its hosts
    and the name of the socket that Core opened for it (T059), ``unavailable`` when Core could
    not open one, and ``none`` for anything else."""
    if isinstance(value, dict) and value.get("network") == "unavailable":
        return {"network": "unavailable", "hosts": ()}
    if not isinstance(value, dict) or value.get("network") != "allowlist":
        return {"network": "none", "hosts": ()}
    hosts = value.get("hosts")
    if (
        not isinstance(hosts, list)
        or not hosts
        or len(hosts) > 2048
        or not all(
            isinstance(host, str)
            and 0 < len(host) <= 255
            and host.isascii()
            and host.isprintable()
            and " " not in host
            for host in hosts
        )
    ):
        return {"network": "none", "hosts": ()}
    socket = value.get("socket")
    if not isinstance(socket, str) or not EGRESS_SOCKET.fullmatch(socket):
        return {"network": "unavailable", "hosts": ()}
    return {"network": "allowlist", "hosts": tuple(hosts), "egress_socket": socket}


async def report_coding_event(
    run_id: str, attempt_id: str, event_type: str, details: dict
) -> None:
    """A session's opening or closing, for the Run's ledger. Best effort."""
    async with _connection() as client:
        response = await client.post(
            "/v1/internal/sandbox/coding-events",
            json={
                "run_id": run_id,
                "attempt_id": attempt_id,
                "event_type": event_type,
                "details": details,
            },
        )
        response.raise_for_status()


async def hold_session_time(
    session_id: str, run_id: str, attempt_id: str, lifetime_seconds: int
) -> int | None:
    """Core's hold of a new session's time, before the session starts (spec 016): the seconds
    that it covers, or None where the platform bills no session time."""
    async with _connection() as client:
        response = await client.post(
            "/v1/internal/sandbox/coding-billing/open",
            json={
                "session_id": session_id,
                "run_id": run_id,
                "attempt_id": attempt_id,
                "max_seconds": lifetime_seconds,
            },
            timeout=httpx.Timeout(45, connect=5),
        )
    if response.status_code == 404:  # an older Core, which bills nothing
        return None
    if response.status_code == 402:
        raise NoCredit
    if response.status_code != 200:
        raise BillingUnavailable
    answer = response.json()
    if answer.get("billed") is False:
        return None
    seconds = answer.get("max_seconds")
    if (
        answer.get("billed") is not True
        or not isinstance(seconds, int)
        or isinstance(seconds, bool)
        or seconds < 1
    ):
        raise BillingUnavailable
    return seconds


async def report_session_time(session_id: str, elapsed_ms: int, opened: bool) -> bool:
    """How long a billed session ran, or that it never started; whether Core recorded it."""
    async with _connection() as client:
        response = await client.post(
            "/v1/internal/sandbox/coding-billing/close",
            json={"session_id": session_id, "elapsed_ms": elapsed_ms, "opened": opened},
            timeout=httpx.Timeout(15, connect=5),
        )
    # 404: Core has no such session, so it holds nothing for it.
    return response.status_code in (200, 404)
