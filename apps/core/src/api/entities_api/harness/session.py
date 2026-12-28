"""The session an engine holds while it executes an Agent Mode Run (spec 014).

``open_session`` is called once, when the engine begins to execute a Run. It decides, from the
Run's own snapshot, whether the harness applies at all (ordinary chat gets ``None`` and the
engine does what it always did), and, if it does, whether this worker may execute the Run:

* first execution                      a new attempt (epoch) is begun and the worker holds its lease;
* the previous worker released the Run (it handed a tool to the client) the same attempt goes on;
* a worker holds the lease and is alive  ``HarnessBusy``: the caller must not touch the Run;
* the lease has gone stale              the previous worker is presumed lost: its attempt is
                                        ended as failed, a new attempt begins, and the Actions that
                                        were open are returned so that the engine can close them.

The attempt number is the generation. Every write the engine makes to the Run or its Actions
carries the epoch id of the attempt it executes under, and the services refuse a write whose
attempt is no longer the newest (``hooks.assert_current``): a worker that was presumed lost and
wakes up later is fenced out.

Nothing here re-runs a tool. An Action that was open when its worker was lost has an unknown
outcome, because the tool may or may not have run, and the harness says so to the model and to
the ledger instead of running it again.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from projectdavid_orm.projectdavid_orm.execution_ledger import RunExecutionEpoch
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.db.isolation import read_committed
from src.api.entities_api.harness import lease, recorder
from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.harness.activation import run_is_agent_mode
from src.api.entities_api.harness.errors import HarnessBusy, HarnessFenced
from src.api.entities_api.models.models import Action, Message, Run
from src.api.entities_api.services.execution_ledger_service import (
    ExecutionLedgerService,
    LedgerConflict,
)
from src.api.entities_api.services.logging_service import LoggingUtility
from src.api.entities_api.services.request_activity import run_tracked_sync
from src.api.entities_api.utilities.reply_calls import call_ids
from src.api.entities_api.utilities.safe_errors import ACTION_OUTCOME_UNKNOWN

LOG = LoggingUtility()
_LEDGER = ExecutionLedgerService()

STARTED = "started"
CONTINUED = "continued"
RECOVERED = "recovered"

# An Action in one of these statuses may still be waiting for the client that must run its tool.
_AWAITING_CLIENT = frozenset({"", "pending", "action_required", "requires_action"})


@dataclass(frozen=True)
class Unresolved:
    """An Action that its worker left open: the outcome of its tool is unknown."""

    action_id: str
    tool_name: str
    tool_call_id: Optional[str]
    status: str


@dataclass
class Opened:
    session: "HarnessSession"
    kind: str
    unresolved: List[Unresolved]
    # The attempt this one took over from (a recovery only): what that attempt held ends with it.
    superseded_attempt_id: Optional[str] = None


class HarnessSession:
    """The lease and the record of one worker's execution of one Agent Mode Run."""

    def __init__(
        self,
        *,
        run_id: str,
        thread_id: str,
        assistant_id: str,
        epoch_id: str,
        generation: int,
        turn: int,
        budget: int,
        actor_id: Optional[str] = None,
        owner_id: Optional[str] = None,
    ) -> None:
        self.run_id = run_id
        self.thread_id = thread_id
        self.assistant_id = assistant_id
        self.epoch_id = epoch_id
        self.generation = generation
        self.turn = turn
        self.budget = budget
        # The harness's actor of the attempt and the Run's owner: the engine binds them to the
        # Run's accounting scope, so that the attempt's model calls are claimed under them.
        self.actor_id = actor_id
        self.owner_id = owner_id
        self.fenced = False
        self._stop: Optional[asyncio.Event] = None
        self._beat: Optional["asyncio.Future[None]"] = None

    # --- transactions ---------------------------------------------------------------------

    async def _transaction(self, work: Callable[[Session], object]):
        def run():
            with SessionLocal.begin() as db:
                read_committed(db)
                return work(db)

        return await run_tracked_sync(run)

    def _mine(self, db: Session) -> Optional[RunExecutionEpoch]:
        """The attempt this session holds, locked (the Run first, then its attempt).

        ``HarnessFenced`` when a newer attempt exists: this worker was presumed lost and must
        stop. None when the attempt is merely over (the Run reached a terminal status, whoever
        ended it): there is nothing left to record, and the engine stops at its own check of
        the Run's status.
        """
        recorder.lock_run(db, self.run_id)
        epoch = recorder.lock_epoch(db, self.epoch_id)
        newest = recorder.latest_epoch(db, self.run_id, lock=True)
        if epoch is None or newest is None or newest.id != epoch.id:
            self.fenced = True
            raise HarnessFenced("The Run is executed by a newer attempt.")
        if epoch.state not in v.ACTIVE_EPOCH_STATES:
            return None
        return epoch

    # --- the engine's boundaries ----------------------------------------------------------

    async def assert_current(self) -> None:
        """Stop a worker that was superseded, and renew the lease of one that was not."""

        def work(db: Session) -> None:
            epoch = self._mine(db)
            if epoch is not None:
                lease.renew(db, epoch.id)

        await self._transaction(work)

    async def turn_started(self, turn: int, status: str) -> None:
        self.turn = turn

        def work(db: Session) -> None:
            epoch = self._mine(db)
            if epoch is None:
                return
            recorder.record(
                db,
                epoch.id,
                v.TURN_STARTED,
                details={"turn": turn, "status": recorder.clean_text(status)},
            )

        await self._transaction(work)

    async def checkpoint(self, turn: int, outcome: str) -> None:
        """Record that a turn reached a boundary: every Action of the turn has its status."""

        def work(db: Session) -> None:
            epoch = self._mine(db)
            if epoch is None:
                return
            run = db.get(Run, self.run_id)
            recorder.record_checkpoint(db, epoch, run, turn, outcome=outcome)

        await self._transaction(work)

    async def release(self, status: str) -> None:
        """Hand the Run back (a client must run a tool): nobody holds the lease from now on."""
        await self.close()

        def work(db: Session) -> None:
            epoch = self._mine(db)
            if epoch is None:
                return
            recorder.record(
                db,
                epoch.id,
                v.SESSION_RELEASED,
                details={"status": recorder.clean_text(status)},
            )

        await self._transaction(work)

    async def record_context(
        self,
        event_type: str,
        details: dict,
        *,
        summary: Optional[dict] = None,
        evidence_sha256: Optional[str] = None,
    ) -> Optional[int]:
        """Record one change to what a coding Run's calls see (spec 016 phase 3).

        A mask or truncation boundary, or a summary: the summary's message and the event that
        makes it trusted (INV-COD-13) become durable together or not at all. Returns the event's
        id, or None when the attempt is over and nothing was written; a superseded worker gets
        ``HarnessFenced`` and writes nothing.
        """

        def work(db: Session) -> Optional[int]:
            epoch = self._mine(db)
            if epoch is None:
                return None
            if summary is not None:
                db.add(Message(**summary))
                db.flush()
            event = recorder.record(
                db,
                epoch.id,
                event_type,
                details=details,
                evidence_sha256=evidence_sha256,
            )
            return int(event.id)

        return await self._transaction(work)

    async def take_in(self, messages: List[dict], turn: int) -> bool:
        """Write the owner's messages that a turn boundary took in (spec 016 T079, PI-20).

        The thread's ``user`` messages, in their order, and the event that records how many
        a turn took in become durable together or not at all. False when the attempt is over
        and nothing was written; a superseded worker gets ``HarnessFenced`` and writes nothing.
        """

        def work(db: Session) -> bool:
            epoch = self._mine(db)
            if epoch is None:
                return False
            for row in messages:
                db.add(Message(**row))
                # One at a time, so that the thread's order is the order they were sent in.
                db.flush()
            recorder.record(
                db,
                epoch.id,
                v.CODING_STEERING_TAKEN,
                details={"turn": turn, "steering_messages": len(messages)},
            )
            return True

        return await self._transaction(work)

    # --- the heartbeat --------------------------------------------------------------------

    def start_heartbeat(self) -> None:
        """Renew the lease while the worker works, however long one turn or one tool takes."""
        if self._beat is not None:
            return
        self._stop = asyncio.Event()
        self._beat = asyncio.ensure_future(self._heartbeat())

    async def _heartbeat(self) -> None:
        assert self._stop is not None
        interval = lease.heartbeat_seconds()
        while not self._stop.is_set():
            try:
                # Waiting on an event, not sleeping, so that stopping is immediate.
                await asyncio.wait_for(self._stop.wait(), timeout=interval)
                return
            except asyncio.TimeoutError:
                pass
            if self._stop.is_set():
                return

            try:
                alive = await self._transaction(
                    lambda db: lease.renew(db, self.epoch_id)
                )
            except Exception as exc:  # a failed renewal is retried at the next beat
                LOG.warning(
                    "HARNESS ▸ lease renewal failed for run %s: %s", self.run_id, exc
                )
                continue
            if not alive:
                return

    async def close(self) -> None:
        """Stop renewing and drain any outstanding heartbeat transaction."""
        if self._stop is not None:
            self._stop.set()

        beat = self._beat
        if beat is not None:
            await asyncio.shield(beat)
            if self._beat is beat:
                self._beat = None

    # --- recovery -------------------------------------------------------------------------

    async def resolve_unresolved(
        self,
        native_exec,
        items: List[Unresolved],
        *,
        is_client_tool: Callable[[str], bool],
    ) -> int:
        """Close what a lost worker left open, without running anything again.

        An Action of a tool that the client runs and that has not been answered still waits for
        its client and is left alone. Every other open Action has an unknown outcome: it is
        failed and the ledger records it. Then every call of the Run's replies that no later
        tool message answers gets one that says so: a model call that follows an assistant tool
        call without its answer is refused by most providers. That covers a call for which no
        Action was made yet, one whose Action had ended before its answer was written and one
        that a takeover which died between its writes left, and a second takeover writes nothing
        twice. Returns the number of Actions closed.
        """
        waiting: set = set()
        closed: List[Unresolved] = []
        for item in items:
            if item.status in _AWAITING_CLIENT and is_client_tool(item.tool_name):
                if item.tool_call_id:
                    waiting.add(item.tool_call_id)
                continue
            await native_exec.update_action_status(
                item.action_id,
                "failed",
                result={"outcome": "unknown", "detail": ACTION_OUTCOME_UNKNOWN},
            )
            closed.append(item)

        for call_id, action_id in await self._unanswered(closed, waiting):
            await native_exec.submit_tool_output(
                thread_id=self.thread_id,
                assistant_id=self.assistant_id,
                tool_call_id=call_id,
                content=ACTION_OUTCOME_UNKNOWN,
                action_id=action_id,
                is_error=True,
            )
        for item in closed:
            await self._record_unresolved(item)
        return len(closed)

    async def _unanswered(
        self, closed: List[Unresolved], waiting: set
    ) -> List[Tuple[str, Optional[str]]]:
        """``(call id, action id)`` of every call to answer, in the order the replies made them.

        A call is answered by a tool message that follows the last reply that asked for its id:
        some providers use an id again in a later reply, and an answer written now can only be
        read as the answer to that later one. The Actions just closed whose call stands in no
        reply are answered if the thread holds no answer at all.
        """

        def work(db: Session) -> List[Tuple[str, Optional[str]]]:
            replies = db.execute(
                select(Message.sequence_no, Message.content)
                .where(
                    Message.thread_id == self.thread_id,
                    Message.run_id == self.run_id,
                    Message.role == "assistant",
                )
                .order_by(Message.sequence_no)
            ).all()
            asked: dict = {}  # call id -> place of the last reply that asked for it
            for sequence, content in replies:
                for call_id in call_ids(content):
                    asked.pop(call_id, None)
                    asked[call_id] = sequence
            answers = db.execute(
                select(Message.sequence_no, Message.tool_call_id).where(
                    Message.thread_id == self.thread_id, Message.role == "tool"
                )
            ).all()
            actions = dict(
                db.execute(
                    select(Action.tool_call_id, Action.id)
                    .where(Action.run_id == self.run_id)
                    .order_by(Action.triggered_at, Action.id)
                ).all()
            )
            found: List[Tuple[str, Optional[str]]] = [
                (call_id, actions.get(call_id))
                for call_id, sequence in asked.items()
                if call_id not in waiting
                and not any(
                    answered == call_id and at > sequence for at, answered in answers
                )
            ]
            written = {answered for _, answered in answers}
            for item in closed:
                call_id = item.tool_call_id
                if call_id and call_id not in asked and call_id not in written:
                    found.append((call_id, item.action_id))
                    written.add(call_id)
            return found

        return await self._transaction(work)

    async def _record_unresolved(self, item: Unresolved) -> None:
        def work(db: Session) -> None:
            epoch = self._mine(db)
            if epoch is None:
                return
            recorder.record(
                db,
                epoch.id,
                v.ACTION_UNRESOLVED,
                action_id=item.action_id,
                tool_call_id=item.tool_call_id,
                details={
                    "tool_name": recorder.clean_text(item.tool_name or "unknown"),
                    "status": "failed",
                    "reason_code": v.REASON_OUTCOME_UNKNOWN,
                    "turn": self.turn,
                },
            )

        await self._transaction(work)


# --- opening a session -------------------------------------------------------------------------


def _is_delegated_child(db: Session, run_id: str) -> bool:
    return (
        db.execute(
            select(RunExecutionEpoch.id)
            .where(
                RunExecutionEpoch.run_id == run_id,
                RunExecutionEpoch.root_run_id != run_id,
            )
            .limit(1)
        ).first()
        is not None
    )


def _reserve(db: Session, run: Run, *, new_attempt: bool = False) -> RunExecutionEpoch:
    try:
        return _LEDGER.reserve_epoch(
            db, run_id=run.id, root_run_id=run.id, new_attempt=new_attempt
        )
    except LedgerConflict:
        if new_attempt:
            raise
        # The newest attempt is over although the Run is not: begin the next one.
        return _LEDGER.reserve_epoch(
            db, run_id=run.id, root_run_id=run.id, new_attempt=True
        )


def _open_actions(db: Session, run_id: str) -> List[Unresolved]:
    rows = (
        db.execute(
            select(Action)
            .where(
                Action.run_id == run_id,
                or_(
                    Action.status.is_(None),
                    Action.status.notin_(sorted(v.TERMINAL_ACTION_STATUSES)),
                ),
            )
            .order_by(Action.triggered_at, Action.id)
        )
        .scalars()
        .all()
    )
    return [
        Unresolved(
            action_id=row.id,
            tool_name=row.tool_name or "",
            tool_call_id=row.tool_call_id,
            status=recorder.status_text(row.status),
        )
        for row in rows
    ]


def _open(db: Session, run_id: str, budget: int) -> Optional[Opened]:
    read_committed(db)
    run = db.get(Run, run_id)
    if run is None or not run_is_agent_mode(run):
        return None
    # A cancel or another worker may have the Run at this moment: what follows is decided from
    # the Run as it is once they have let go of it.
    run = _LEDGER.lock_run_for_admission(db, run_id=run_id)
    status = recorder.status_text(run.status)
    if status in v.TERMINAL_RUN_STATUSES or _is_delegated_child(db, run_id):
        return None

    epoch = recorder.lock_epoch(db, _reserve(db, run).id)
    actor_id = recorder.harness_actor_id(db, epoch.id)
    unresolved: List[Unresolved] = []
    superseded: Optional[str] = None

    if actor_id is None:
        kind = STARTED
    else:
        state = lease.lease_state(db, epoch)
        if state == lease.HELD:
            raise HarnessBusy("A worker holds the lease of this Run.")
        if state == lease.RELEASED:
            kind = CONTINUED
        else:
            kind = RECOVERED
            unresolved = _open_actions(db, run_id)
            recorder.record(
                db,
                epoch.id,
                v.LEASE_EXPIRED,
                details={
                    "reason_code": v.REASON_LEASE_EXPIRED,
                    "attempt": epoch.epoch_number,
                },
            )
            _LEDGER.retire_actor(db, actor_id=actor_id)
            _LEDGER.complete_epoch(db, epoch_id=epoch.id, terminal_status="failed")
            superseded = epoch.id
            epoch = recorder.lock_epoch(db, _reserve(db, run, new_attempt=True).id)
            actor_id = None

    if actor_id is None:
        actor = _LEDGER.reserve_actor(
            db,
            epoch_id=epoch.id,
            slot=v.ACTOR_SLOT,
            execution_role=v.ACTOR_ROLE,
            ephemeral=False,
        )
        _LEDGER.activate_actor(
            db,
            actor_id=actor.id,
            assistant_id=run.assistant_id,
            model=run.model or None,
        )
        actor_id = actor.id

    details = {
        "status": recorder.clean_text(status),
        "attempt": epoch.epoch_number,
        "turn": int(run.current_turn or 0),
        "turn_budget": int(budget),
    }
    if kind == RECOVERED:
        details["reason_code"] = v.REASON_LEASE_EXPIRED
    recorder.record(
        db,
        epoch.id,
        {
            STARTED: v.SESSION_STARTED,
            CONTINUED: v.SESSION_CONTINUED,
            RECOVERED: v.SESSION_RECOVERED,
        }[kind],
        details=details,
    )
    session = HarnessSession(
        run_id=run.id,
        thread_id=run.thread_id,
        assistant_id=run.assistant_id,
        epoch_id=epoch.id,
        generation=epoch.epoch_number,
        turn=int(run.current_turn or 0),
        budget=int(budget),
        actor_id=actor_id,
        owner_id=run.user_id,
    )
    return Opened(
        session=session,
        kind=kind,
        unresolved=unresolved,
        superseded_attempt_id=superseded,
    )


async def open_session(run_id: str, *, budget: int) -> Optional[Opened]:
    """Begin to execute ``run_id`` under the harness, or None when it is ordinary chat.

    Raises ``HarnessBusy`` when another worker holds the Run. The lease and the first record of
    the session are written by one transaction.
    """

    def work() -> Optional[Opened]:
        with SessionLocal.begin() as db:
            return _open(db, run_id, budget)

    return await run_tracked_sync(work)
