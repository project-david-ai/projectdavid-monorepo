"""One Run and everyone who writes to its record (specs/006-execution-ledger, PI-22).

An engine, the Run's owner, a client that answers a tool, another worker, the recovery program,
the sandbox service and the workers of a research tree write to one Run's record, each from a
process of its own. ``Scene`` is such a Run, with what each of them does to it; ``WRITERS`` names
every writer. ``test_run_record_locks.py`` reads off the locks that they ask for, and
``test_mysql_meetings.py`` lets two of them meet on a real server.
"""

from __future__ import annotations

import asyncio
import io
import json
import time
import uuid

from projectdavid_common import ValidationInterface as schemas
from projectdavid_orm import Action, Run, Thread
from projectdavid_orm.projectdavid_orm.execution_ledger import (
    EvidenceRetentionHold,
    ExecutionActor,
    ExecutionEvent,
    RunExecutionEpoch,
)
from sqlalchemy import select

from src.api.entities_api.clients.inference_usage_persistence import (
    DurableInferenceAccounting,
)
from src.api.entities_api.daemons import agent_run_recovery, evidence_holds
from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.harness.session import Unresolved, open_session
from src.api.entities_api.services import coding_approval
from src.api.entities_api.services.actions_service import ActionService
from src.api.entities_api.services.conversation_cleanup import (
    forget_deleted_conversations,
)
from src.api.entities_api.services.evidence_retention import expire_evidence
from src.api.entities_api.services.execution_lifecycle_reconciler import (
    ExecutionLifecycleReconciler,
)
from src.api.entities_api.services.inference_usage_service import AttemptReservation
from src.api.entities_api.services.message_service import MessageService
from src.api.entities_api.services.native_execution_service import (
    NativeExecutionService,
)
from src.api.entities_api.services.runs_service import RunService

from invariant_support import principal


class Scene:
    """A coding Run in Agent Mode, and what each of its writers does."""

    def __init__(self, db, make):
        self.db, self.make = db, make
        owner = make.user()
        thread, assistant = make.thread(owner), make.assistant(owner)
        run = make.run(
            owner, thread, assistant, status="in_progress", agent_mode="autonomous"
        )
        run.tools = [{"type": "coding", "mode": "approve", "environment": "standard"}]
        db.commit()
        self.owner, self.thread, self.assistant = owner.id, thread.id, assistant.id
        self.run, self.admin = run.id, make.user(is_admin=True).id
        self.session = None  # the attempt that a worker holds, once it opened the Run
        self.worker = None  # the Run of a research worker, once the Run has delegated
        db.commit()

    # --- the engine

    def asks(self):
        """A worker asks for the Run."""
        return asyncio.run(open_session(self.run, budget=200))

    def opens(self):
        """A worker asks for the Run, and is the one whose writes follow."""
        opened = self.asks()
        self.session = opened.session if opened is not None else None
        return opened

    def loses_its_worker(self) -> None:
        self.db.get(RunExecutionEpoch, self.session.epoch_id).last_seen_at = 1
        self.db.commit()

    def native(self):
        native = NativeExecutionService()
        native.harness = self.session
        return native

    def writes(self, name, *args, **kwargs):
        """A write of the worker's session, or of its engine's service."""
        target = getattr(self.session, name, None) or getattr(self.native(), name)
        return asyncio.run(target(*args, **kwargs))

    def begins(self, tool="my_function", **result):
        """The engine begins an Action; its id."""
        action = self.writes(
            "create_action",
            tool_name=tool,
            run_id=self.run,
            tool_call_id="call_1",
            function_args={"operation": "run"},
        )
        if result:
            self.db.get(Action, action.id).result = result
            self.db.commit()
        return action.id

    def row(self, role, content):
        sender = self.owner if role == "user" else self.assistant
        return {
            "id": f"msg_{uuid.uuid4().hex[:12]}",
            "object": "message",
            "thread_id": self.thread,
            "role": role,
            "content": content,
            "sender_id": sender,
            "created_at": 1,
            "meta_data": json.dumps({}),
        }

    def claims(self, *, session=None, run_id=None):
        """A model call is claimed: the worker's (``session``), or another Run's."""
        with SessionLocal() as db:
            run = db.get(Run, run_id or self.run)
        identity = AttemptReservation(
            attempt_id=uuid.uuid4().hex,
            owner_user_id=run.user_id,
            provider="openai",
            requested_model="model-x",
            upstream_model="model-x",
            run_id=run.id,
            thread_id=run.thread_id,
            requested_assistant_id=run.assistant_id,
            root_run_id=run.id if session else None,
            effective_assistant_id=run.assistant_id if session else None,
            execution_epoch_id=session.epoch_id if session else None,
            execution_actor_id=session.actor_id if session else None,
        )
        DurableInferenceAccounting()._claim(identity)

    # --- the others

    def client_begins(self):
        return ActionService().create_action(
            schemas.ActionCreate(tool_name="f", run_id=self.run, function_args={}),
            user_id=self.owner,
        )

    def client_answers(self, action_id):
        return ActionService().update_action_status(
            action_id,
            schemas.ActionUpdate(status="completed", result={"ok": True}),
            user_id=self.owner,
        )

    def client_claims(self, action_id):
        """A program of the owner's says that it runs the call now."""
        return ActionService().update_action_status(
            action_id, schemas.ActionUpdate(status="processing"), user_id=self.owner
        )

    def client_hands_in(self, action_id, content):
        """A program of the owner's hands in what its function answered."""
        message = schemas.MessageCreate(
            thread_id=self.thread,
            assistant_id=self.assistant,
            role="tool",
            tool_id=action_id,
            content=content,
        )
        return MessageService().submit_tool_output(message, user_id=self.owner)

    def cancels(self):
        return RunService().cancel_run(self.run, user_id=self.owner)

    def sandbox_reports(self):
        """The sandbox service opened a session for the attempt."""
        from src.api.entities_api.routers.sandbox_auth_router import (
            CodingEventReport,
            record_coding_session_event,
        )

        report = CodingEventReport(
            run_id=self.run,
            attempt_id=self.session.epoch_id,
            event_type=v.CODING_SESSION_OPENED,
            details={"mode": "build", "environment": "standard"},
        )
        with SessionLocal() as db:
            return record_coding_session_event(
                report, db=db, auth_key=principal(self.admin)
            )

    def sandbox_asks(self, action_id):
        """The sandbox service asks whether the call may run."""
        from src.api.entities_api.routers.sandbox_auth_router import _admit_coding_call

        return _admit_coding_call(
            {
                "sub": f"run_{self.run}",
                "type": "coding",
                "scopes": ["coding"],
                "attempt_id": self.session.epoch_id,
                "action_id": action_id,
            }
        )

    # --- a research tree

    def supervisor(self):
        """The root's supervisor, reserved in the attempt; its reservation."""
        return self.writes(
            "reserve_execution_actor",
            run_id=self.run,
            slot="supervisor",
            execution_role="research_supervisor",
        )

    def delegates(self):
        """A worker's Run is made; what binds it to its tree comes back as a call."""
        self.supervisor()
        action = self.begins("delegate_research_task")
        owner = self.db.get(Run, self.run).user
        child = self.make.run(
            owner,
            self.make.thread(owner),
            self.make.assistant(owner),
            status="in_progress",
        )
        child.meta_data = {
            "root_run_id": self.run,
            "parent_run_id": self.run,
            "parent_action_id": action,
        }
        self.db.commit()
        self.worker = child.id
        link = dict(
            parent_run_id=self.run,
            child_run_id=child.id,
            parent_action_id=action,
            worker_assistant_id=child.assistant_id,
            worker_model="model-x",
        )
        self.db.commit()
        return lambda: self.writes("link_research_delegation", **link)

    def works_in_a_tree(self):
        if self.worker is None:
            self.delegates()()
        return self

    # --- what is left behind

    def events(self) -> list:
        self.db.expire_all()
        rows = self.db.execute(
            select(ExecutionEvent)
            .where(ExecutionEvent.origin_run_id == self.run)
            .order_by(ExecutionEvent.id)
        ).scalars()
        return [row.event_type for row in rows]

    def attempts(self) -> list:
        self.db.expire_all()
        rows = self.db.execute(
            select(RunExecutionEpoch).order_by(RunExecutionEpoch.epoch_number)
        ).scalars()
        return [row.state for row in rows]


# --- what each writer finds, and its write ---


def _summary(s):
    def write():
        row = s.row("system", "so far")
        details = {"summary_message_id": row["id"], "turn": 1}
        return s.writes("record_context", v.CONTEXT_SUMMARISED, details, summary=row)

    return write


def _unresolved(s):
    item = Unresolved(s.begins(), "my_function", "call_1", "pending")
    return lambda: s.writes("_record_unresolved", item)


def _engine_ends(s, status):
    s.begins()
    return lambda: s.writes("update_run_status", s.run, status)


def _with_an_open_action(s, write):
    s.begins()
    return write


def _lost(s, write):
    s.begins()
    s.loses_its_worker()
    return write


def _released(s):
    s.writes("release", "action_required")
    return s.opens


def _tool_message(s):
    return lambda: s.writes(
        "submit_tool_output",
        thread_id=s.thread,
        assistant_id=s.assistant,
        tool_call_id="call_1",
        content="an answer",
    )


def _reply(s):
    return lambda: MessageService().save_assistant_message_chunk(
        thread_id=s.thread,
        content="a reply",
        role="assistant",
        assistant_id=s.assistant,
        sender_id=s.assistant,
        is_last_chunk=True,
        run_id=s.run,
        harness_epoch_id=s.session.epoch_id,
        bind_generated_artifacts=True,
    )


def _reconciles(s):
    """The ledger's repair program finds an ended worker whose record says that it still works."""
    s.works_in_a_tree()
    run = s.db.get(Run, s.worker)
    run.status = "completed"
    actor = s.db.execute(
        select(ExecutionActor.id)
        .join(RunExecutionEpoch, RunExecutionEpoch.id == ExecutionActor.epoch_id)
        .where(RunExecutionEpoch.run_id == s.worker)
    ).scalar_one()
    s.db.commit()
    return lambda: ExecutionLifecycleReconciler().reconcile_terminal(
        actor, dry_run=False
    )


def _retires(s):
    s.works_in_a_tree()
    RunService().update_run_status(s.worker, "completed")
    return lambda: s.writes("retire_research_worker_actor", child_run_id=s.worker)


def _supervisor_works(s):
    actor = s.supervisor()["actor"]["id"]
    return lambda: s.writes(
        "activate_execution_actor", actor_id=actor, assistant_id=s.assistant
    )


def _supervisor_leaves(s):
    actor = s.supervisor()["actor"]["id"]
    return lambda: s.writes("retire_execution_actor", actor_id=actor)


def _research_step(s):
    s.works_in_a_tree()
    arguments = {"q": "x"}
    return lambda: s.writes(
        "research_control",
        s.worker,
        operation="tool",
        tool_name="perform_web_search",
        arguments=arguments,
    )


def _forgets(s):
    """The conversation is gone, and nothing was heard of the Run since: the hourly pass."""
    if s.worker is None:
        s.begins()
    s.db.delete(s.db.get(Thread, s.thread))
    s.db.commit()
    now = int(time.time()) + 3 * 86_400
    return lambda: forget_deleted_conversations(now=now)


def _expires(s):
    """A year has passed over a research tree."""
    s.works_in_a_tree()
    now = int(time.time()) + 366 * 86_400
    return lambda: expire_evidence(now=now)


def _holds(s, *arguments):
    """An operator places or releases a hold on the evidence of the Run; what was answered."""
    out = io.StringIO()
    status = evidence_holds.main([str(each) for each in arguments], out=out)
    return status, out.getvalue().split(" hold=")[0]


def _is_held(s):
    s.works_in_a_tree()
    words = ("--case", "case-1", "--reason", "investigation", "--by", "admin_1")
    return lambda: _holds(s, "place", s.worker, *words)


def _is_released(s):
    _is_held(s)()
    hold = s.db.scalars(select(EvidenceRetentionHold.id)).one()
    s.db.rollback()
    return lambda: _holds(s, "release", hold)


#: Everyone who writes to a Run's record, or checks its attempt before writing elsewhere: what is
#: there before, and then the write itself.
WRITERS = {
    "a worker continues the Run": _released,
    "a worker takes the Run over": lambda s: _lost(s, s.opens),
    "the worker renews its lease": lambda s: lambda: s.writes("assert_current"),
    "a turn starts": lambda s: lambda: s.writes("turn_started", 1, "in_progress"),
    "a turn ends": lambda s: lambda: s.writes("checkpoint", 1, "continue"),
    "the Run is handed over": lambda s: lambda: s.writes("release", "action_required"),
    "a summary is stored": _summary,
    "steering is taken in": lambda s: lambda: s.writes(
        "take_in", [s.row("user", "the other file")], 1
    ),
    "recovery closes an Action": _unresolved,
    "an Action begins": lambda s: s.begins,
    "a client begins an Action": lambda s: s.client_begins,
    "an Action ends": lambda s: (
        lambda action: lambda: s.writes("update_action_status", action, "completed")
    )(s.begins()),
    "a client ends an Action": lambda s: (
        lambda action: lambda: s.client_answers(action)
    )(s.begins()),
    "the Run waits": lambda s: _engine_ends(s, "action_required"),
    "the Run fails": lambda s: _engine_ends(s, "failed"),
    "the Run counts its turn": lambda s: lambda: s.writes(
        "update_run_fields", s.run, current_turn=1
    ),
    "a tool's answer is stored": _tool_message,
    "a reply is stored": _reply,
    "a model call is claimed": lambda s: lambda: s.claims(session=s.session),
    "the owner cancels": lambda s: _with_an_open_action(s, s.cancels),
    "the client goes away": lambda s: _with_an_open_action(
        s, lambda: s.writes("cancel_execution_tree", s.run)
    ),
    "the recovery program": lambda s: _lost(s, lambda: agent_run_recovery.close(s.run)),
    "the owner decides a call": lambda s: (
        lambda action: lambda: coding_approval.decide(action, s.owner, "approve")
    )(s.begins("terminal", approval="required", operation="run")),
    "a decision's time runs out": lambda s: (
        lambda action: lambda: coding_approval.close_wait(action)
    )(s.begins("terminal", approval="required", operation="run")),
    "the sandbox asks for a call": lambda s: (
        lambda action: lambda: s.sandbox_asks(action)
    )(s.begins("terminal", approval="approved", operation="run")),
    "the sandbox reports": lambda s: s.sandbox_reports,
    # a research tree, in Agent Mode or not
    "a supervisor is reserved": lambda s: s.supervisor,
    "a supervisor works": _supervisor_works,
    "a supervisor leaves": _supervisor_leaves,
    "an attempt is completed": lambda s: lambda: s.writes(
        "complete_execution_epoch", epoch_id=s.session.epoch_id, status="completed"
    ),
    "a worker is delegated to": lambda s: s.delegates(),
    "a worker's model call is claimed": lambda s: (
        lambda tree: lambda: tree.claims(run_id=tree.worker)
    )(s.works_in_a_tree()),
    "a worker's step is counted": _research_step,
    "a worker is retired": _retires,
    "a tree's client goes away": lambda s: (
        lambda tree: lambda: tree.writes("cancel_execution_tree", tree.run)
    )(s.works_in_a_tree()),
    "the ledger's repair": _reconciles,
    "its conversation is deleted": _forgets,
    "its evidence expires": _expires,
    "its evidence is held": _is_held,
    "a hold is released": _is_released,
}
