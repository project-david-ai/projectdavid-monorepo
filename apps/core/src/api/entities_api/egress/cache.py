"""The egress proxy's cache of anonymous downloads (spec 016 T083; contracts/egress-and-abuse.md,
section 9; INV-COD-31).

Pure code, standard library only, and nothing here touches a file, a socket or the network: the
proxy hands over the parts of a request and of an answer, and this module decides what may be
kept, keeps it in memory and serves it back.

* **What is kept.** A download that a session made anonymously: a ``GET`` to a host of its list
  (never one of the operator's private origins, and never one for which the session carries the
  owner's credential, INV-COD-30) whose request asks nothing of a cache (no ``Cache-Control``,
  ``Range`` or condition) and whose answer its host made fit to keep: status 200, a lifetime
  that it named, nothing private to one client, complete and not larger than one object may be.
* **For whom.** The owner's hash opens every key, so a session never reads, and never learns of,
  an answer that another owner's session downloaded: no owner can tell by timing that another
  fetched something, and none can put an answer there for another.
* **How much.** In memory only (no volume, nothing written), at most the operator's size; one
  owner's answers fill at most a quarter of it, and the owner's oldest go first, then the least
  recently used of all; answers still arriving hold at most that size again; an answer is served
  for at most an hour, whatever its host says.
"""

from __future__ import annotations

import re
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

KIB = 1024
MIB = 1024 * KIB

#: The operator sets the cache in whole megabytes, from none (off, the default) to this many.
MAX_CACHE_MB = 4096
#: The largest answer (its body) that is kept, and never more than the cache can give an owner.
MAX_OBJECT = 64 * MIB
#: The longest, in seconds, that an answer is served without its host being asked again.
MAX_LIFETIME = 3600
#: What an entry costs besides its body (its key and headers), so that small answers add up.
OVERHEAD = 1024
#: An owner's answers fill at most one part in this many of the cache.
OWNER_PARTS = 4
#: How often, in seconds, the answers that expired are swept out of the cache.
SWEEP_SECONDS = 60
#: The longest request target, and the longest ``Accept`` or ``Accept-Encoding``, of a key.
MAX_TARGET = 2048
MAX_FIELD = 256

#: A request with one of these asks something that a cache does not answer: an answer that is
#: fresh, a part, a condition, or a credential.
UNCACHED_REQUEST = frozenset(
    {
        "authorization",
        "cache-control",
        "if-match",
        "if-modified-since",
        "if-none-match",
        "if-range",
        "if-unmodified-since",
        "pragma",
        "proxy-authorization",
        "range",
    }
)
#: The request headers that the key holds, and so the ones an answer may vary by and be kept.
VARIED = frozenset({"accept", "accept-encoding"})
#: What an answer may say that it varies by and still be kept: the two headers of the key, and
#: ``Authorization``, which no request that is kept or served carries (a request that has one asks
#: something of a cache and has no key), so an answer to such a request has nothing to vary by.
ANSWER_VARIES = VARIED | {"authorization"}
#: What an answer says that is kept and given again; everything else is the host's own.
KEPT_HEADERS = frozenset(
    {
        "cache-control",
        "content-disposition",
        "content-encoding",
        "content-language",
        "content-type",
        "date",
        "etag",
        "expires",
        "last-modified",
        "vary",
    }
)
#: What an answer may say and not be kept: it is not for every client, or must not be stored.
REFUSED_DIRECTIVES = frozenset({"no-cache", "no-store", "private"})
_SECONDS = re.compile(r"[0-9]{1,18}")
_LENGTH = re.compile(r"[0-9]{1,12}")

#: A key: the owner's hash, the host, the request target, ``Accept`` and ``Accept-Encoding``.
Key = tuple


def request_key(
    owner: str,
    host: str,
    method: str,
    target: str,
    headers: Iterable[tuple[str, str]],
) -> Optional[Key]:
    """The key of a request that may be answered from the cache and kept in it, or None when it
    may not: only a ``GET`` whose request asks nothing of a cache, with at most one ``Accept``
    and one ``Accept-Encoding`` (the headers that an answer may vary by), each of a sane length.
    ``headers`` are (lower-case name, value) pairs; ``target`` is the origin form."""
    if method != "GET" or len(target) > MAX_TARGET:
        return None
    seen: dict[str, str] = {}
    for name, value in headers:
        if name in UNCACHED_REQUEST:
            return None
        if name in VARIED:
            if name in seen or len(value) > MAX_FIELD:
                return None
            seen[name] = value.strip()
    return (
        owner,
        host,
        target,
        seen.get("accept", ""),
        seen.get("accept-encoding", ""),
    )


def lifetime(
    status: int, headers: Iterable[tuple[str, str]]
) -> Optional[tuple[int, int]]:
    """How long an answer may be served from the cache and how old its host said that it was,
    ``(seconds, age)``; None when it may not be kept: not a 200, no lifetime named (a guess is
    not made), one that must not be stored or is private to a client, a variation by anything but
    the headers of ``ANSWER_VARIES``, or a header that is not as it should be. A cookie that the
    answer sets does not matter: the proxy hands none on to a guest and asks every host without
    the guest's cookies, and what is kept holds no ``Set-Cookie``. ``headers`` are (lower-case
    name, value) pairs of the answer."""
    if status != 200:
        return None
    directives: dict[str, str] = {}
    age = 0
    for name, value in headers:
        if name == "vary":
            if any(
                part.strip().lower() not in ANSWER_VARIES
                for part in value.split(",")
                if part.strip()
            ):
                return None
        elif name == "age":
            if not _SECONDS.fullmatch(value.strip()):
                return None
            age = int(value.strip())
        elif name == "cache-control":
            for part in value.split(","):
                token, _equals, argument = part.strip().partition("=")
                token = token.strip().lower()
                if not token:
                    continue
                if token in directives:
                    return None  # said twice: not read
                directives[token] = argument.strip().strip('"')
    if REFUSED_DIRECTIVES & directives.keys():
        return None
    for token in ("s-maxage", "max-age"):
        if token in directives:
            named = directives[token]
            break
    else:
        return None
    if not _SECONDS.fullmatch(named):
        return None
    seconds = min(int(named) - age, MAX_LIFETIME)
    return (seconds, age) if seconds > 0 else None


@dataclass(frozen=True)
class Hit:
    """An answer from the cache: its kept headers and then its ``Age``, and its body."""

    headers: tuple
    body: bytes


@dataclass(frozen=True)
class _Entry:
    headers: tuple
    body: bytes
    stored: float
    expires: float
    age: int
    cost: int


class EgressCache:
    """Answers kept in memory for the sessions of one owner each (INV-COD-31)."""

    def __init__(
        self, capacity: int, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.capacity = capacity
        self.clock = clock
        self.entries: "OrderedDict[Key, _Entry]" = OrderedDict()
        #: Bytes kept (bodies and overhead), in all and for each owner, and the bytes of the
        #: answers that are still arriving.
        self.used = 0
        self.owned: dict[str, int] = {}
        self.pending = 0
        self.swept = clock()

    def __len__(self) -> int:
        return len(self.entries)

    @property
    def owner_limit(self) -> int:
        """The most that one owner's answers fill."""
        return self.capacity // OWNER_PARTS

    @property
    def object_limit(self) -> int:
        """The largest body that is kept: one that, with its overhead, fits an owner's share."""
        return min(MAX_OBJECT, self.owner_limit - OVERHEAD)

    def get(self, key: Key) -> Optional[Hit]:
        """The answer kept for this key, while it is fresh; the one used last stays longest."""
        entry = self.entries.get(key)
        if entry is None:
            return None
        now = self.clock()
        if now >= entry.expires:
            self._drop(key)
            return None
        self.entries.move_to_end(key)
        age = entry.age + int(now - entry.stored)
        return Hit(entry.headers + (("age", str(age)),), entry.body)

    def begin(self, key: Key) -> "Capture":
        return Capture(self, key)

    def put(
        self,
        key: Key,
        headers: tuple,
        body: bytes,
        seconds: int,
        age: int,
    ) -> bool:
        """Keeps an answer, after the owner's oldest and then the least recently used of all
        have made room for it; False when it can never fit."""
        cost = len(body) + OVERHEAD
        if cost > self.owner_limit:
            return False
        now = self.clock()
        self._sweep(now)
        self._drop(key)
        owner = key[0]
        while self.owned.get(owner, 0) + cost > self.owner_limit:
            # The owner's count is of the owner's entries, so there is an oldest one.
            self._drop(next(k for k in self.entries if k[0] == owner))
        while self.used + cost > self.capacity and self.entries:
            self._drop(next(iter(self.entries)))
        self.entries[key] = _Entry(headers, body, now, now + seconds, age, cost)
        self.used += cost
        self.owned[owner] = self.owned.get(owner, 0) + cost
        return True

    def forget(self, owner: str) -> int:
        """Every answer kept for an owner goes at once (the owner's account is erased)."""
        keys = [key for key in self.entries if key[0] == owner]
        for key in keys:
            self._drop(key)
        return len(keys)

    def _drop(self, key: Key) -> None:
        entry = self.entries.pop(key, None)
        if entry is None:
            return
        self.used -= entry.cost
        remaining = self.owned.get(key[0], 0) - entry.cost
        if remaining > 0:
            self.owned[key[0]] = remaining
        else:
            self.owned.pop(key[0], None)

    def _sweep(self, now: float) -> None:
        if now - self.swept < SWEEP_SECONDS:
            return
        self.swept = now
        for key in [k for k, e in self.entries.items() if now >= e.expires]:
            self._drop(key)


class Capture:
    """The answer to one request while it passes through: kept only if its head says that it
    may be, and only while it stays within one object's limit and the room for answers that are
    still arriving. The proxy calls ``response`` with the head, ``add`` with each piece of the
    body, ``finish`` at its end and ``close`` whatever happened."""

    def __init__(self, cache: EgressCache, key: Key) -> None:
        self.cache = cache
        self.key = key
        self.active = False
        self.chunks: list[bytes] = []
        self.size = 0
        self.headers: tuple = ()
        self.seconds = 0
        self.age = 0
        self.length: Optional[int] = None

    def response(self, status: int, headers: Iterable[tuple[bytes, bytes]]) -> None:
        self.discard()
        named = [
            (name.decode("ascii", "replace").lower(), value.decode("latin-1"))
            for name, value in headers
        ]
        kept = lifetime(status, named)
        if kept is None:
            return
        lengths = [value.strip() for name, value in named if name == "content-length"]
        length = int(lengths[0]) if lengths and _LENGTH.fullmatch(lengths[0]) else None
        chunked = any(
            name == "transfer-encoding" and "chunked" in value.lower()
            for name, value in named
        )
        if length is None and not chunked:
            return  # its end is the connection's: a cut cannot be told from the end
        if length is not None and length > self.cache.object_limit:
            return
        self.seconds, self.age = kept
        self.length = length
        self.headers = tuple(
            (name, value) for name, value in named if name in KEPT_HEADERS
        )
        self.active = True

    def add(self, data: bytes) -> None:
        if not self.active:
            return
        cache = self.cache
        if (
            self.size + len(data) > cache.object_limit
            or cache.pending + len(data) > cache.capacity
        ):
            self.discard()
            return
        self.chunks.append(bytes(data))
        self.size += len(data)
        cache.pending += len(data)

    def finish(self) -> bool:
        """The answer arrived whole: kept, unless its length was not the one it declared."""
        if not self.active:
            return False
        body = b"".join(self.chunks)
        complete = self.length is None or self.length == len(body)
        headers, seconds, age = self.headers, self.seconds, self.age
        self.discard()
        if not complete:
            return False
        return self.cache.put(self.key, headers, body, seconds, age)

    def discard(self) -> None:
        self.cache.pending -= self.size
        self.chunks = []
        self.size = 0
        self.active = False

    close = discard
