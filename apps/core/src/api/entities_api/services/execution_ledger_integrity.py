"""Anchors and a verifier for the execution event hash chain (INV-LED-05, GAP-17).

``ExecutionLedgerService.append_event`` links every event to its predecessor by digest.
That alone proves nothing: whoever can write the table can rewrite a whole chain
consistently. The chain becomes evidence only when somebody holds a copy of its head that
the database cannot reach. This module provides both halves.

* ``anchor_epoch_heads`` publishes, for every epoch that was active in a window, how many
  events its chain holds and the digest of the last one. The publication goes to an
  *anchor sink* outside the database: a directory that keeps them for as long as the
  evidence itself (the default where the stack mounts a volume for it), the log of the
  process (the default elsewhere, collected by whatever ships the container's output) or an
  append-only file.
* ``verify_epoch_chain`` and ``verify_ledger`` recompute chains from the stored rows and
  compare them with anchors that an operator collected from the sink: the Nth event of an
  epoch must still carry the anchored digest, and the epoch must not hold fewer events than
  it did.

An anchor carries an epoch id, a count, a digest and a time. It holds no payload, no owner
and no run, so storing it elsewhere reveals nothing about the work.

The anchors protect only what had been published before the alteration. The window between
two cycles, and any event whose transaction stays open longer than the overlap, is not yet
covered, and an operator who keeps the anchors in the same database has gained nothing.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import (
    Callable,
    Dict,
    Iterable,
    Iterator,
    List,
    Optional,
    Protocol,
    Sequence,
    Tuple,
)

from projectdavid_orm.projectdavid_orm.execution_ledger import (
    ExecutionEvent,
    RunExecutionEpoch,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.api.entities_api.services.execution_ledger_service import (
    EVENT_RECORD_FIELDS,
    EVIDENCE_PERIOD_SECONDS,
    event_record_digest,
)

ANCHOR_MARKER = "LEDGER_ANCHOR"
ANCHOR_VERSION = 2
# Where a stack mounts the volume of the anchors. No image holds this directory.
ANCHOR_VOLUME = "/app/ledger_anchors"

DEFAULT_INTERVAL_SECONDS = 300
# A cycle re-reads the epochs that were active this long before the previous cycle began, so
# an event whose transaction commits a little after it was flushed is still published.
DEFAULT_OVERLAP_SECONDS = 600
# The first cycle of a process has no previous cycle; it reaches back this far.
DEFAULT_LOOKBACK_SECONDS = 86_400

_BATCH_SIZE = 500
_DIGEST = re.compile(r"[0-9a-f]{64}")
# What an anchor of each version holds. The first did not say when its epoch was last alive.
_FIRST_KEYS = frozenset({"v", "epoch_id", "event_count", "head_digest", "anchored_at"})
_ANCHOR_KEYS = {1: _FIRST_KEYS, ANCHOR_VERSION: _FIRST_KEYS | {"last_seen_at"}}

anchor_log = logging.getLogger("execution_ledger.anchor")


class AnchorFormatError(ValueError):
    """A line carries the anchor marker but not a well-formed anchor."""


@dataclass(frozen=True)
class LedgerAnchor:
    """The head of one epoch's chain at one moment: the count and the last digest."""

    epoch_id: str
    event_count: int
    head_digest: str
    anchored_at: int
    #: The epoch's last sign of life by then: its evidence is due to go a period after that,
    #: however late the anchor was published. An anchor of version 1 does not say it.
    last_seen_at: Optional[int] = None

    def to_line(self) -> str:
        record = {
            name: value for name, value in vars(self).items() if value is not None
        }
        record["v"] = 1 if self.last_seen_at is None else ANCHOR_VERSION
        payload = json.dumps(record, sort_keys=True, separators=(",", ":"))
        return f"{ANCHOR_MARKER} {payload}"


def _is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def parse_anchor_line(line: str) -> Optional[LedgerAnchor]:
    """The anchor a log or file line carries, or None when it is not an anchor line.

    A line that has the marker but a damaged payload is an error, not noise: an operator
    who loses an anchor must hear about it.
    """
    start = line.find(ANCHOR_MARKER + " ")
    if start < 0:
        return None
    text = line[start + len(ANCHOR_MARKER) + 1 :].strip()
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise AnchorFormatError("the anchor payload is not JSON") from exc
    if not isinstance(data, dict) or not _is_count(data.get("v")):
        raise AnchorFormatError("the anchor payload names no version")
    if data["v"] not in _ANCHOR_KEYS:
        raise AnchorFormatError(f"unsupported anchor version {data['v']!r}")
    if set(data) != _ANCHOR_KEYS[data["v"]]:
        raise AnchorFormatError("the anchor payload has the wrong fields")
    epoch_id = data["epoch_id"]
    if not isinstance(epoch_id, str) or not 0 < len(epoch_id) <= 64:
        raise AnchorFormatError("the anchor names no epoch")
    if not _is_count(data["event_count"]) or data["event_count"] < 1:
        raise AnchorFormatError("the anchor counts no events")
    digest = data["head_digest"]
    if not isinstance(digest, str) or _DIGEST.fullmatch(digest) is None:
        raise AnchorFormatError("the anchor digest is not a lowercase SHA-256")
    times = [data[name] for name in ("anchored_at", "last_seen_at") if name in data]
    if not all(_is_count(at) and at >= 0 for at in times):
        raise AnchorFormatError("the anchor time is not a Unix time")
    del data["v"]
    return LedgerAnchor(**data)


def read_anchors(lines: Iterable[str]) -> List[LedgerAnchor]:
    """Every anchor in a stream of lines; lines without the marker are skipped."""
    anchors = []
    for number, line in enumerate(lines, start=1):
        try:
            anchor = parse_anchor_line(line)
        except AnchorFormatError as exc:
            raise AnchorFormatError(f"line {number}: {exc}") from exc
        if anchor is not None:
            anchors.append(anchor)
    return anchors


# ---------------------------------------------------------------------------------------
# Sinks
# ---------------------------------------------------------------------------------------


class AnchorSink(Protocol):
    def publish(self, anchors: Sequence[LedgerAnchor]) -> None:
        """Write every anchor somewhere the database cannot reach, or raise."""


class LogAnchorSink:
    """One INFO line per anchor on the ``execution_ledger.anchor`` logger."""

    def publish(self, anchors: Sequence[LedgerAnchor]) -> None:
        for anchor in anchors:
            anchor_log.info("%s", anchor.to_line())


class FileAnchorSink:
    """Appends one line per anchor to a file and forces it to disk."""

    def __init__(self, path: str) -> None:
        self._path = path

    def publish(self, anchors: Sequence[LedgerAnchor]) -> None:
        text = "".join(anchor.to_line() + "\n" for anchor in anchors)
        with open(self._path, "a", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())


class DirectoryAnchorSink:
    """One file a month in a directory.

    A container's log is kept for weeks and the ledger for a year, so anchors that stand only in
    the log are gone long before the evidence that they prove. These go after it, a month at a
    time (``evidence_retention.py``).
    """

    _NAME = "ledger-anchors-%Y-%m.log"

    def __init__(self, path: str, *, clock: Callable[[], float] = time.time) -> None:
        self._directory = Path(path)
        self._clock = clock

    def publish(self, anchors: Sequence[LedgerAnchor]) -> None:
        month = datetime.fromtimestamp(self._clock(), timezone.utc)
        self._directory.mkdir(parents=True, exist_ok=True)
        path = self._directory / month.strftime(self._NAME)
        FileAnchorSink(str(path)).publish(anchors)

    def files(self) -> Dict[Path, datetime]:
        """The files of anchors, each with the end of its month."""
        found = {}
        for path in sorted(self._directory.glob("*")):
            try:
                month = datetime.strptime(path.name, self._NAME)
            except ValueError:
                continue  # not one of ours
            years, months = divmod(month.year * 12 + month.month, 12)
            found[path] = datetime(years, months + 1, 1, tzinfo=timezone.utc)
        return found

    def drop_before(self, moment: int, *, dry_run: bool = False) -> int:
        """Remove the months that were over at ``moment``. Returns how many."""
        old = [path for path, end in self.files().items() if end.timestamp() <= moment]
        for path in [] if dry_run else old:
            path.unlink(missing_ok=True)
        return len(old)


def build_anchor_sink(spec: Optional[str]) -> AnchorSink:
    """The sink a configuration names: ``log``, ``file:<path>`` or ``dir:<path>``. Without one,
    the volume of the anchors where the stack mounts it, else the log.

    An unknown name is an error. Falling back to the log would hide a mistyped setting
    behind a daemon that looks healthy.
    """
    spec = (spec or "").strip()
    if not spec and os.path.isdir(ANCHOR_VOLUME):
        return DirectoryAnchorSink(ANCHOR_VOLUME)
    if spec in ("", "log"):
        return LogAnchorSink()
    if spec.startswith("file:") and spec[len("file:") :].strip():
        return FileAnchorSink(spec[len("file:") :].strip())
    if spec.startswith("dir:") and spec[len("dir:") :].strip():
        return DirectoryAnchorSink(spec[len("dir:") :].strip())
    raise ValueError(
        f"unknown ledger anchor sink {spec!r}: use 'log', 'file:<path>' or 'dir:<path>'"
    )


# ---------------------------------------------------------------------------------------
# Publishing anchors
# ---------------------------------------------------------------------------------------


def _chunks(items: Sequence[str], size: int) -> Iterator[Sequence[str]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def anchor_epoch_heads(
    db: Session,
    sink: AnchorSink,
    *,
    since: Optional[int],
    now: Optional[int] = None,
) -> int:
    """Publish the head of every epoch that was active at or after ``since``.

    ``since`` is a Unix time compared with the epoch's ``last_seen_at``; None selects every
    epoch that holds events. Returns how many anchors were published. Nothing is written to
    the database.
    """
    stamp = int(time.time()) if now is None else now
    alive_at = func.coalesce(
        RunExecutionEpoch.last_seen_at, RunExecutionEpoch.created_at
    )
    selection = select(RunExecutionEpoch.id, alive_at).order_by(RunExecutionEpoch.id)
    if since is not None:
        selection = selection.where(RunExecutionEpoch.last_seen_at >= since)
    seen = dict(db.execute(selection).tuples().all())

    published = 0
    for chunk in _chunks(list(seen), _BATCH_SIZE):
        heads = db.execute(
            select(
                ExecutionEvent.epoch_id,
                func.count(ExecutionEvent.id),
                func.max(ExecutionEvent.id),
            )
            .where(ExecutionEvent.epoch_id.in_(chunk))
            .group_by(ExecutionEvent.epoch_id)
            .order_by(ExecutionEvent.epoch_id)
        ).all()
        if not heads:
            continue
        digests = dict(
            db.execute(
                select(ExecutionEvent.id, ExecutionEvent.record_digest).where(
                    ExecutionEvent.id.in_([head[2] for head in heads])
                )
            ).all()
        )
        anchors = [
            LedgerAnchor(
                epoch_id=epoch_id,
                event_count=count,
                head_digest=digests[head_id],
                anchored_at=stamp,
                last_seen_at=seen[epoch_id],
            )
            for epoch_id, count, head_id in heads
            if digests.get(head_id)
        ]
        if anchors:
            sink.publish(anchors)
            published += len(anchors)
    return published


class LedgerAnchorer:
    """Runs anchoring cycles and remembers how far the last successful one reached.

    A cycle that fails, because the sink refused a write, leaves the window where it was, so
    the next cycle covers the same epochs again instead of skipping them.
    """

    def __init__(
        self,
        sink: AnchorSink,
        *,
        lookback_seconds: int = DEFAULT_LOOKBACK_SECONDS,
        overlap_seconds: int = DEFAULT_OVERLAP_SECONDS,
        session_factory: Optional[Callable[[], Session]] = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if session_factory is None:
            from src.api.entities_api.db.database import SessionLocal

            session_factory = SessionLocal
        self._sink = sink
        self._lookback = lookback_seconds
        self._overlap = overlap_seconds
        self._session_factory = session_factory
        self._clock = clock
        self._reached: Optional[int] = None

    def run_once(self, *, everything: bool = False) -> int:
        started = int(self._clock())
        if everything:
            since: Optional[int] = None
        elif self._reached is None:
            since = started - self._lookback
        else:
            since = self._reached - self._overlap
        db = self._session_factory()
        try:
            published = anchor_epoch_heads(db, self._sink, since=since, now=started)
        finally:
            db.close()
        self._reached = started
        return published


# ---------------------------------------------------------------------------------------
# Verifying
# ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ChainProblem:
    kind: str
    event_id: Optional[int]
    detail: str


@dataclass(frozen=True)
class ChainReport:
    epoch_id: str
    event_count: int
    head_digest: Optional[str]
    anchors_checked: int
    problems: Tuple[ChainProblem, ...] = ()
    #: The epoch is gone, and by its anchors its evidence was due to go (INV-LED-09).
    expired: bool = False

    @property
    def ok(self) -> bool:
        return not self.problems


def _stored_record(event: ExecutionEvent) -> Dict[str, object]:
    return {name: getattr(event, name) for name in EVENT_RECORD_FIELDS}


def _last_sign(anchors: List[LedgerAnchor]) -> int:
    """When these anchors of one epoch last saw it alive.

    One of version 1 holds only when it was published, which was long after the epoch's end where
    somebody anchored everything. It counts for the events that no newer anchor covers.
    """
    dated = [anchor for anchor in anchors if anchor.last_seen_at is not None]
    covered = max((anchor.event_count for anchor in dated), default=0)
    return max(
        [anchor.last_seen_at for anchor in dated]
        + [
            anchor.anchored_at
            for anchor in anchors
            if anchor.last_seen_at is None and anchor.event_count > covered
        ]
    )


def verify_epoch_chain(
    db: Session,
    epoch_id: str,
    anchors: Iterable[LedgerAnchor] = (),
    *,
    now: Optional[int] = None,
) -> ChainReport:
    """Recompute one epoch's chain from the stored rows and compare it with its anchors.

    Without anchors this finds an event that was edited or removed from the middle of the
    chain. It cannot see a chain that was rewritten consistently, or one that lost its
    newest events: that is what the anchors are for.
    """
    mine = [anchor for anchor in anchors if anchor.epoch_id == epoch_id]
    if db.get(RunExecutionEpoch, epoch_id) is None:
        now = int(time.time()) if now is None else now
        # Evidence goes after its period, so an epoch that no anchor saw alive since then is
        # gone as it should be. One with a younger sign of life went before its time.
        expired = bool(mine) and _last_sign(mine) < now - EVIDENCE_PERIOD_SECONDS
        missing = ChainProblem(
            "epoch_missing",
            None,
            "the epoch is not in the database (an erased account removes its "
            "epochs; otherwise the epoch was deleted)",
        )
        return ChainReport(
            epoch_id=epoch_id,
            event_count=0,
            head_digest=None,
            anchors_checked=len(mine),
            problems=() if expired else (missing,),
            expired=expired,
        )

    events = list(
        db.execute(
            select(ExecutionEvent)
            .where(ExecutionEvent.epoch_id == epoch_id)
            .order_by(ExecutionEvent.id)
        ).scalars()
    )
    problems: List[ChainProblem] = []
    previous_digest: Optional[str] = None
    for position, event in enumerate(events, start=1):
        if event.previous_digest != previous_digest:
            if position == 1:
                link = "the first event of the epoch names a predecessor"
            else:
                link = (
                    f"event {position} does not follow the digest of event "
                    f"{position - 1}"
                )
            problems.append(ChainProblem("bad_link", event.id, link))
        if event.record_digest != event_record_digest(_stored_record(event)):
            problems.append(
                ChainProblem(
                    "bad_digest",
                    event.id,
                    f"event {position} no longer matches its digest",
                )
            )
        previous_digest = event.record_digest

    for anchor in mine:
        if anchor.event_count > len(events):
            problems.append(
                ChainProblem(
                    "anchor_ahead",
                    None,
                    f"{anchor.event_count} events were anchored at {anchor.anchored_at}, "
                    f"{len(events)} remain",
                )
            )
        elif events[anchor.event_count - 1].record_digest != anchor.head_digest:
            problems.append(
                ChainProblem(
                    "anchor_mismatch",
                    events[anchor.event_count - 1].id,
                    f"event {anchor.event_count} no longer carries the digest anchored "
                    f"at {anchor.anchored_at}",
                )
            )

    return ChainReport(
        epoch_id=epoch_id,
        event_count=len(events),
        head_digest=events[-1].record_digest if events else None,
        anchors_checked=len(mine),
        problems=tuple(problems),
    )


@dataclass(frozen=True)
class LedgerVerification:
    reports: Tuple[ChainReport, ...] = field(default_factory=tuple)

    @property
    def epochs(self) -> int:
        return len(self.reports)

    @property
    def events(self) -> int:
        return sum(report.event_count for report in self.reports)

    @property
    def anchors(self) -> int:
        return sum(report.anchors_checked for report in self.reports)

    @property
    def expired(self) -> int:
        return sum(report.expired for report in self.reports)

    @property
    def failed(self) -> Tuple[ChainReport, ...]:
        return tuple(report for report in self.reports if not report.ok)

    @property
    def ok(self) -> bool:
        return not self.failed


def verify_ledger(
    db: Session,
    *,
    anchors: Iterable[LedgerAnchor] = (),
    epoch_ids: Optional[Sequence[str]] = None,
    now: Optional[int] = None,
) -> LedgerVerification:
    """Verify the named epochs, or every epoch of the database and every anchored one."""
    anchors = list(anchors)
    by_epoch: Dict[str, List[LedgerAnchor]] = defaultdict(list)
    for anchor in anchors:
        by_epoch[anchor.epoch_id].append(anchor)
    if epoch_ids is None:
        stored = set(db.execute(select(RunExecutionEpoch.id)).scalars())
        selected = sorted(stored | set(by_epoch))
    else:
        selected = sorted(set(epoch_ids))
    return LedgerVerification(
        reports=tuple(
            verify_epoch_chain(db, epoch_id, by_epoch.get(epoch_id, ()), now=now)
            for epoch_id in selected
        )
    )
