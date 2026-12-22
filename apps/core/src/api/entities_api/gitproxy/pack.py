"""The git proxy's bounded pack reader (spec 016 phase 2c; contracts/git-push.md, section 5,
research D54).

It reads the pack of a push for one thing: the commits that it holds and their parents, so that
the proxy can prove that the push creates or fast-forwards the session's branch (INV-COD-21). It
reads version 2 packs with SHA-1 ids only, inflates every object with bounds on the objects, the
inflated bytes and the commits it keeps, resolves deltas inside the pack only and never trusts a
commit that it could not resolve: such a commit is simply not in the pack, so a walk through it
leaves the pack and the proxy asks the host, which has never heard of it, and refuses. It runs in
the proxy's unprivileged container, on bytes that the guest wrote (research R18).
"""

from __future__ import annotations

import hashlib
import re
import struct
import zlib
from collections import deque
from dataclasses import dataclass
from typing import Optional

COMMIT, TREE, BLOB, TAG, OFS_DELTA, REF_DELTA = 1, 2, 3, 4, 6, 7
NAMES = {COMMIT: b"commit", TREE: b"tree", BLOB: b"blob", TAG: b"tag"}
_HEX40 = re.compile(rb"[0-9a-f]{40}")
CHUNK = 1 << 16


class PackError(ValueError):
    """A pack that is not one this reader accepts: the push is refused."""


@dataclass(frozen=True)
class PackLimits:
    max_objects: int = 1_000_000
    max_inflated: int = 1 << 30
    #: Commits (and the deltas that make them) are kept in memory to find their ids.
    max_kept: int = 64 << 20


DEFAULT_LIMITS = PackLimits()


def _inflate(
    view: memoryview, offset: int, end: int, size: int, keep: bool, budget: list[int]
) -> tuple[Optional[bytes], int]:
    """The object's zlib stream at ``offset``: its bytes when ``keep``, and where it ends."""
    stream = zlib.decompressobj()
    kept: list[bytes] = []
    produced = 0
    position = offset
    while not stream.eof:
        if position >= end:
            raise PackError("truncated object")
        data: bytes = bytes(view[position : min(position + CHUNK, end)])
        position += len(data)
        while True:
            try:
                piece = stream.decompress(data, CHUNK)
            except zlib.error:
                raise PackError("bad zlib stream") from None
            produced += len(piece)
            budget[0] -= len(piece)
            if produced > size or budget[0] < 0:
                raise PackError("inflated size")
            if keep:
                kept.append(piece)
            if stream.eof:
                break
            data = stream.unconsumed_tail
            if not data:
                break
    if produced != size:
        raise PackError("object size")
    position -= len(stream.unused_data)
    return (b"".join(kept) if keep else None), position


def delta_sizes(delta: bytes) -> tuple[int, int, int]:
    """What a delta says first: the size of its base and of its result, and where its
    instructions start."""
    position = 0
    sizes: list[int] = []
    try:
        for _ in range(2):
            size = shift = 0
            while True:
                byte = delta[position]
                position += 1
                size |= (byte & 0x7F) << shift
                shift += 7
                if not byte & 0x80:
                    break
                if shift > 63:
                    raise PackError("delta header")
            sizes.append(size)
    except IndexError:
        raise PackError("delta truncated") from None
    return sizes[0], sizes[1], position


def apply_delta(base: bytes, delta: bytes) -> bytes:
    """git's delta format: the result of ``delta`` on ``base``."""
    source_size, result_size, position = delta_sizes(delta)
    if source_size != len(base):
        raise PackError("delta sizes")
    out = bytearray()
    try:
        while position < len(delta):
            op = delta[position]
            position += 1
            if op & 0x80:
                start = length = 0
                for bit in range(4):
                    if op & (1 << bit):
                        start |= delta[position] << (8 * bit)
                        position += 1
                for bit in range(3):
                    if op & (1 << (4 + bit)):
                        length |= delta[position] << (8 * bit)
                        position += 1
                length = length or 0x10000
                if start + length > len(base):
                    raise PackError("delta copy")
                out += base[start : start + length]
            elif op:
                if position + op > len(delta):
                    raise PackError("delta insert")
                out += delta[position : position + op]
                position += op
            else:
                raise PackError("delta op")
            if len(out) > result_size:
                raise PackError("delta result")
    except IndexError:
        raise PackError("delta truncated") from None
    if len(out) != result_size:
        raise PackError("delta result")
    return bytes(out)


def commit_parents(content: bytes) -> tuple[str, ...]:
    """The parents that a commit's header names, in order."""
    lines = content.split(b"\n", 1 + 4096)
    if (
        not lines
        or not lines[0].startswith(b"tree ")
        or not _HEX40.fullmatch(lines[0][5:])
    ):
        raise PackError("commit header")
    parents: list[str] = []
    for line in lines[1:]:
        if not line.startswith(b"parent "):
            break
        parent = line[7:]
        if not _HEX40.fullmatch(parent):
            raise PackError("commit parent")
        parents.append(parent.decode("ascii"))
    return tuple(parents)


def object_id(kind: int, content: bytes) -> str:
    header = NAMES[kind] + b" %d\0" % len(content)
    return hashlib.sha1(header + content, usedforsecurity=False).hexdigest()


def read_commits(
    data: bytes, limits: PackLimits = DEFAULT_LIMITS
) -> dict[str, tuple[str, ...]]:
    """The commits of a version 2 pack, by id, with their parents. ``PackError`` otherwise."""
    view = memoryview(data)
    if len(view) < 32 or bytes(view[:4]) != b"PACK":
        raise PackError("not a pack")
    version, count = struct.unpack(">II", bytes(view[4:12]))
    if version != 2:
        raise PackError("pack version")
    if count > limits.max_objects:
        raise PackError("too many objects")
    end = len(view) - 20
    digest = hashlib.sha1(view[:end], usedforsecurity=False).digest()
    if digest != bytes(view[end:]):
        raise PackError("pack checksum")
    budget = [limits.max_inflated]
    kept_budget = [limits.max_kept]
    #: The resolved type of each object by offset (None: a delta that could not be resolved).
    kinds: dict[int, Optional[int]] = {}
    #: The content of each commit by offset, for deltas that build on it.
    contents: dict[int, bytes] = {}
    by_id: dict[str, int] = {}
    commits: dict[str, tuple[str, ...]] = {}
    #: The deltas on an id, by that id: the base may come after them.
    waiting: dict[str, list[tuple[int, bytes]]] = {}

    def keep(size: int) -> bool:
        if kept_budget[0] < size:
            return False
        kept_budget[0] -= size
        return True

    def add_commit(at: int, content: bytes) -> str:
        identifier = object_id(COMMIT, content)
        kinds[at] = COMMIT
        contents[at] = content
        by_id[identifier] = at
        commits[identifier] = commit_parents(content)
        return identifier

    def add_delta(at: int, base_at: int, delta: bytes) -> Optional[str]:
        # A delta of a few bytes can make as much as may be kept, so the size that it states is
        # asked for before a byte is built.
        if not keep(delta_sizes(delta)[1]):
            return None
        return add_commit(at, apply_delta(contents[base_at], delta))

    offset = 12
    try:
        for _ in range(count):
            start = offset
            if offset >= end:
                raise PackError("truncated pack")
            byte = view[offset]
            offset += 1
            kind = (byte >> 4) & 7
            size = byte & 0x0F
            shift = 4
            while byte & 0x80:
                byte = view[offset]
                offset += 1
                size |= (byte & 0x7F) << shift
                shift += 7
                if shift > 63:
                    raise PackError("object header")
            if kind == OFS_DELTA:
                byte = view[offset]
                offset += 1
                distance = byte & 0x7F
                while byte & 0x80:
                    byte = view[offset]
                    offset += 1
                    distance = ((distance + 1) << 7) | (byte & 0x7F)
                    if distance > start:
                        raise PackError("delta base offset")
                base_at = start - distance
                if distance <= 0 or base_at not in kinds:
                    raise PackError("delta base offset")
                base_kind = kinds[base_at]
                wanted = base_kind == COMMIT and keep(size)
                delta, offset = _inflate(view, offset, end, size, wanted, budget)
                kinds[start] = base_kind if base_kind != COMMIT else None
                if wanted and delta is not None:
                    add_delta(start, base_at, delta)
            elif kind == REF_DELTA:
                base = bytes(view[offset : offset + 20]).hex()
                offset += 20
                wanted = keep(size)
                delta, offset = _inflate(view, offset, end, size, wanted, budget)
                kinds[start] = None
                if wanted and delta is not None:
                    waiting.setdefault(base, []).append((start, delta))
            elif kind in NAMES:
                wanted = kind == COMMIT and keep(size)
                content, offset = _inflate(view, offset, end, size, wanted, budget)
                if kind == COMMIT:
                    if content is None:
                        kinds[start] = None
                    else:
                        add_commit(start, content)
                else:
                    kinds[start] = kind
            else:
                raise PackError("object type")
    except IndexError:
        raise PackError("truncated pack") from None
    if offset != end:
        raise PackError("trailing bytes")
    # Deltas on an id: only those whose base is a commit of this pack become commits. Each is
    # applied once, when its base is known, whatever the order of the pack.
    ready = list(by_id)
    while ready:
        base = ready.pop()
        for at, delta in waiting.pop(base, ()):
            made = add_delta(at, by_id[base], delta)
            if made is not None:
                ready.append(made)
    return commits


def fast_forward(
    new: str, old: str, commits: dict[str, tuple[str, ...]]
) -> tuple[bool, list[str]]:
    """Walk the parents of ``new`` through the pack's commits. True when the walk reaches
    ``old``; otherwise the commits where it leaves the pack, in the order it met them (the host
    holds them, or the push is not complete)."""
    if new == old:
        return True, []
    seen = {new}
    queue = deque([new])
    leaves: list[str] = []
    while queue:
        commit = queue.popleft()
        parents = commits.get(commit)
        if parents is None:
            leaves.append(commit)
            continue
        for parent in parents:
            if parent == old:
                return True, []
            if parent not in seen:
                seen.add(parent)
                queue.append(parent)
    return False, leaves
