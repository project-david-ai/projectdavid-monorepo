"""What the git proxy forwards, and the fixed texts of what it refuses (spec 016 phase 2c;
contracts/git-push.md, sections 5 and 8).

Pure functions of the request and the session's grant: the proxy (``proxy.py``) applies them in
order, and the first refusal answers the request (INV-COD-20, INV-COD-21). Nothing here reads a
file, opens a connection or logs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

#: The path that the guest's configuration sends git to: ``/<host>/<owner>/<name>``, where the
#: host is the operator's git host (``host.py``); github.com unless the operator names another.
HOST = "github.com"
#: github.com's own API, asked one question only: a commit's ancestry (section 5, step 5).
API_HOST = "api.github.com"

UPLOAD_PACK = "git-upload-pack"
RECEIVE_PACK = "git-receive-pack"

# -- refusals answered with a status and a fixed text (section 8) ---------------------------

REPOSITORY = "repository"
NOT_GIT = "not_git"
CANNOT_PUSH = "cannot_push"
CREDENTIAL = "credential"
TOO_MANY = "too_many"
BUDGET = "budget"
UNREACHABLE = "unreachable"

ANSWERS: dict[str, tuple[int, str]] = {
    REPOSITORY: (403, "This repository is not the coding session's repository."),
    NOT_GIT: (
        403,
        "Only git fetches and pushes of the session's repository are allowed.",
    ),
    CANNOT_PUSH: (403, "This coding session cannot push."),
    CREDENTIAL: (403, "Credentials cannot be sent from a coding session."),
    TOO_MANY: (429, "Too many git requests from this coding session; wait and retry."),
    BUDGET: (403, "The coding session's git budget is spent."),
    UNREACHABLE: (
        502,
        "The repository's host could not be reached from the coding session.",
    ),
}

# -- refusals of a push, answered as git's own report: ``ng <ref> <reason>`` ------------------

OTHER_REF = "other_ref"
DELETION = "deletion"
NOT_FAST_FORWARD = "not_fast_forward"
COMMANDS = "commands"
PUSH_KIND = "push_kind"
PUSH_SIZE = "push_size"

PUSH_REASONS: dict[str, str] = {
    OTHER_REF: "pushes go only to the branch {branch}",
    DELETION: "deleting a branch is not allowed",
    NOT_FAST_FORWARD: (
        "not a fast-forward: fetch and merge instead of rewriting the branch"
    ),
    COMMANDS: "push one branch at a time",
    PUSH_KIND: "this kind of push is not allowed",
    PUSH_SIZE: "the push is larger than this session allows",
}

#: Every refusal code that a log line or a push record may name.
REFUSALS = frozenset(ANSWERS) | frozenset(PUSH_REASONS)

#: The report of a push that left whole for the host and got no whole answer back. It is no
#: refusal: the host may hold the push, so git is told to look before it pushes again (its next
#: push reads the branch from what the host advertises).
ANSWER_LOST = (
    "the host's answer was lost, so the push may have landed: "
    "fetch before pushing again"
)

#: Headers that carry a credential: a request with one is refused (step 3).
CREDENTIAL_HEADERS = frozenset({"authorization", "proxy-authorization"})

#: Capabilities that the push advertisement loses (step 4): git then asks for nothing that the
#: proxy refuses. ``push-cert`` carries a nonce (``push-cert=<nonce>``).
REMOVED_CAPABILITIES = frozenset({"delete-refs", "push-options"})
ADDED_CAPABILITY = "no-thin"

ZERO_ID = "0" * 40
_OBJECT_ID = re.compile(r"[0-9a-f]{40}")
_NAME = re.compile(r"[A-Za-z0-9._-]{1,100}")
_SAFE_PATH = re.compile(r"[A-Za-z0-9._/-]+")
_GIT_PROTOCOL = re.compile(r"version=[0-2]")
_USER_AGENT = re.compile(r"git/[A-Za-z0-9._+-]{1,64}")
MAX_REF = 1024


@dataclass(frozen=True)
class GitRequest:
    """A request of git's smart HTTP protocol for the session's repository."""

    service: str  # UPLOAD_PACK or RECEIVE_PACK
    discovery: (
        bool  # ``GET .../info/refs?service=...``; otherwise the ``POST`` of the service
    )


def same_repository(owner: str, name: str, full_name: str) -> bool:
    """The path's repository is the binding's, compared with case ignored as the host does."""
    if name.endswith(".git"):
        name = name[: -len(".git")]
    if not (_NAME.fullmatch(owner) and _NAME.fullmatch(name)):
        return False
    return f"{owner}/{name}".lower() == full_name.lower()


def classify(
    method: str, target: str, full_name: str, *, may_push: bool, host: str = HOST
) -> tuple[Optional[GitRequest], Optional[str]]:
    """Steps 1 and 2: the repository on the operator's git host ``host``, then the service.
    Returns the request or a refusal."""
    if not target.startswith("/"):
        return None, REPOSITORY
    path, _, query = target.partition("?")
    if not _SAFE_PATH.fullmatch(path) or "//" in path:
        return None, REPOSITORY
    parts = path.split("/")
    # ['', <host>, owner, name, *rest]
    if len(parts) < 4 or parts[1] != host:
        return None, REPOSITORY
    if any(part in (".", "..") for part in parts):
        return None, REPOSITORY
    if not same_repository(parts[2], parts[3], full_name):
        return None, REPOSITORY
    rest = "/" + "/".join(parts[4:]) if len(parts) > 4 else ""
    request: Optional[GitRequest] = None
    if method == "GET" and rest == "/info/refs":
        if query == f"service={UPLOAD_PACK}":
            request = GitRequest(UPLOAD_PACK, True)
        elif query == f"service={RECEIVE_PACK}":
            request = GitRequest(RECEIVE_PACK, True)
    elif method == "POST" and not query and rest == f"/{UPLOAD_PACK}":
        request = GitRequest(UPLOAD_PACK, False)
    elif method == "POST" and not query and rest == f"/{RECEIVE_PACK}":
        request = GitRequest(RECEIVE_PACK, False)
    if request is None:
        # git's dumb protocol, Git LFS, archives, the host's API, other methods and paths.
        return None, NOT_GIT
    if request.service == RECEIVE_PACK and not may_push:
        return None, CANNOT_PUSH
    return request, None


def credential_refusal(headers: list[tuple[str, str]]) -> Optional[str]:
    """Step 3: no credential ever comes from the guest."""
    if any(name in CREDENTIAL_HEADERS for name, _ in headers):
        return CREDENTIAL
    return None


def git_protocol(headers: list[tuple[str, str]]) -> Optional[str]:
    """The guest's ``Git-Protocol`` header when it only names a protocol version."""
    for name, value in headers:
        if name == "git-protocol" and _GIT_PROTOCOL.fullmatch(value.strip()):
            return value.strip()
    return None


def user_agent(headers: list[tuple[str, str]]) -> str:
    """git's own user agent, or a fixed one: nothing else of the guest's goes upstream."""
    for name, value in headers:
        if name == "user-agent" and _USER_AGENT.fullmatch(value.strip()):
            return value.strip()
    return "git/2"


def gzip_body(headers: list[tuple[str, str]]) -> bool:
    """git compresses a large fetch negotiation; that is the only encoding passed on."""
    return any(
        name == "content-encoding" and value.strip().lower() == "gzip"
        for name, value in headers
    )


# -- pkt-lines ---------------------------------------------------------------------------------

FLUSH = b"0000"


class PktError(ValueError):
    """Bytes that are not git's pkt-line framing."""


def pkt(data: bytes) -> bytes:
    if len(data) > 65516:
        raise PktError("too long")
    return b"%04x" % (len(data) + 4) + data


def read_pkt(data: bytes, offset: int) -> tuple[Optional[bytes], int]:
    """One pkt-line at ``offset``: its payload (``None`` for a flush, a delimiter or a
    response end) and the offset after it."""
    head = data[offset : offset + 4]
    if len(head) < 4:
        raise PktError("truncated")
    if not all(character in b"0123456789abcdefABCDEF" for character in head):
        raise PktError("length")
    length = int(head, 16)
    if length in (0, 1, 2):
        return None, offset + 4
    if length < 4 or offset + length > len(data):
        raise PktError("length")
    return data[offset + 4 : offset + length], offset + length


def rewrite_advertisement(body: bytes) -> bytes:
    """Step 4: the answer to ``info/refs?service=git-receive-pack`` without the capabilities
    ``delete-refs``, ``push-options`` and ``push-cert``, and with ``no-thin``."""
    out = bytearray()
    offset = 0
    rewritten = False
    service_seen = False
    while offset < len(body):
        payload, after = read_pkt(body, offset)
        if payload is None:
            out += body[offset:after]
            offset = after
            continue
        if not service_seen and payload.startswith(b"# service="):
            service_seen = True
            out += body[offset:after]
            offset = after
            continue
        if not rewritten and payload.startswith(b"version "):
            out += body[offset:after]
            offset = after
            continue
        if not rewritten:
            if b"\0" not in payload:
                raise PktError("no capabilities")
            refline, _, tail = payload.partition(b"\0")
            newline = tail.endswith(b"\n")
            capabilities = tail.rstrip(b"\n").split(b" ")
            kept = [
                capability
                for capability in capabilities
                if capability
                and capability.decode("ascii", "replace") not in REMOVED_CAPABILITIES
                and not capability.startswith(b"push-cert")
            ]
            if ADDED_CAPABILITY.encode() not in kept:
                kept.append(ADDED_CAPABILITY.encode())
            out += pkt(refline + b"\0" + b" ".join(kept) + (b"\n" if newline else b""))
            rewritten = True
            offset = after
            continue
        out += body[offset:after]
        offset = after
    if not rewritten:
        raise PktError("no reference line")
    return bytes(out)


@dataclass
class PushRequest:
    """The command list of a push, before its pack (``git-receive-pack`` request)."""

    commands: list[tuple[str, str, str]]  # (old id, new id, ref)
    capabilities: list[str]
    shallow: bool
    certificate: bool
    pack_offset: int


def parse_push(body: bytes) -> PushRequest:
    """The command list and where the pack starts; ``PktError`` for anything else."""
    commands: list[tuple[str, str, str]] = []
    capabilities: list[str] = []
    shallow = certificate = False
    offset = 0
    while True:
        payload, offset = read_pkt(body, offset)
        if payload is None:
            break
        line = payload.rstrip(b"\n")
        if line.startswith(b"shallow "):
            shallow = True
            continue
        if line.startswith(b"push-cert"):
            # A signed push: its commands are inside the certificate. They are read only to
            # name the refs in the refusal.
            certificate = True
            if b"\0" in line:
                capabilities = [
                    item.decode("ascii", "replace")
                    for item in line.partition(b"\0")[2].split(b" ")
                    if item
                ]
            while True:
                payload, offset = read_pkt(body, offset)
                if payload is None:
                    raise PktError("certificate")
                inner = payload.rstrip(b"\n")
                if inner == b"push-cert-end":
                    break
                fields = inner.split(b" ")
                if (
                    len(fields) == 3
                    and _OBJECT_ID.fullmatch(fields[0].decode("ascii", "replace"))
                    and _OBJECT_ID.fullmatch(fields[1].decode("ascii", "replace"))
                    and len(commands) < 1024
                ):
                    ref = fields[2].decode("ascii", "replace")
                    if ref and len(ref) <= MAX_REF and ref.isprintable():
                        commands.append((fields[0].decode(), fields[1].decode(), ref))
            continue
        if not commands and b"\0" in line:
            line, _, tail = line.partition(b"\0")
            capabilities = [
                item.decode("ascii", "replace") for item in tail.split(b" ") if item
            ]
        fields = line.split(b" ")
        if len(fields) != 3:
            raise PktError("command")
        old, new, ref = (field.decode("ascii", "replace") for field in fields)
        if not (_OBJECT_ID.fullmatch(old) and _OBJECT_ID.fullmatch(new)):
            raise PktError("object id")
        if not ref or len(ref) > MAX_REF or not ref.isprintable():
            raise PktError("ref")
        commands.append((old, new, ref))
        if len(commands) > 1024:
            raise PktError("commands")
    return PushRequest(commands, capabilities, shallow, certificate, offset)


def push_refusal(push: PushRequest, branch: str) -> Optional[str]:
    """Step 5, before the pack is read: the command list alone."""
    if (
        push.shallow
        or push.certificate
        or "push-options" in push.capabilities
        or any(
            item.startswith("object-format=") and item != "object-format=sha1"
            for item in push.capabilities
        )
    ):
        return PUSH_KIND
    if len(push.commands) != 1:
        return COMMANDS
    _old, new, ref = push.commands[0]
    if ref != "refs/heads/" + branch:
        return OTHER_REF
    if new == ZERO_ID:
        return DELETION
    return None


def push_reason(code: str, branch: str) -> str:
    return PUSH_REASONS[code].format(branch=branch)


def report(refs: list[str], reason: str, capabilities: list[str]) -> bytes:
    """git's status report that refuses every command of a push with one reason, in the form
    that the client asked for (side-band or not), so that git prints the reason."""
    inner = pkt(b"unpack ok\n")
    for ref in refs or ["refs/heads/unknown"]:
        inner += pkt(f"ng {ref} {reason}\n".encode("utf-8", "replace"))
    inner += FLUSH
    if "side-band-64k" in capabilities or "side-band" in capabilities:
        limit = 65515 if "side-band-64k" in capabilities else 995
        out = b""
        for start in range(0, len(inner), limit):
            out += pkt(b"\x01" + inner[start : start + limit])
        return out + FLUSH
    return inner


def host_result(body: bytes, capabilities: list[str]) -> str:
    """What the host answered a forwarded push: ``ok``, ``rejected`` or ``unknown``."""
    stream = body
    try:
        if "side-band-64k" in capabilities or "side-band" in capabilities:
            collected = bytearray()
            offset = 0
            while offset < len(body):
                payload, offset = read_pkt(body, offset)
                if payload is None:
                    break
                if payload[:1] == b"\x01":
                    collected += payload[1:]
            stream = bytes(collected)
        offset = 0
        seen_ok = seen_ng = False
        while offset < len(stream):
            payload, offset = read_pkt(stream, offset)
            if payload is None:
                break
            line = payload.rstrip(b"\n")
            if line.startswith(b"unpack ") and line != b"unpack ok":
                return "rejected"
            if line.startswith(b"ok "):
                seen_ok = True
            elif line.startswith(b"ng "):
                seen_ng = True
    except PktError:
        return "unknown"
    if seen_ng:
        return "rejected"
    return "ok" if seen_ok else "unknown"
