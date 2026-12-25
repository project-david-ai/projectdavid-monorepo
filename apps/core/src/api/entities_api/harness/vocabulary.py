"""The names the Agent Harness writes to the execution ledger (spec 014, data-model.md).

The harness adds no table. It writes ordinary ledger events, in the epoch of the Run, under
one actor slot, with these event types. Every detail it attaches is on the ledger's
allow-list (``ExecutionLedgerService.SAFE_EVENT_DETAIL_KEYS``).
"""

from __future__ import annotations

from typing import Any, Optional

# One actor per execution attempt (epoch): the agent that the Run's own Assistant stands for.
# It is not ephemeral: the Assistant belongs to the user and is never deleted by the harness.
ACTOR_SLOT = "agent"
ACTOR_ROLE = "agent_harness"

# Lease and session
SESSION_STARTED = "agent_session_started"
SESSION_CONTINUED = "agent_session_continued"
SESSION_RECOVERED = "agent_session_recovered"
SESSION_RELEASED = "agent_session_released"
LEASE_EXPIRED = "agent_lease_expired"

# Progress
TURN_STARTED = "agent_turn_started"
CHECKPOINT = "agent_checkpoint"
ACTION_STARTED = "agent_action_started"
ACTION_FINISHED = "agent_action_finished"
ACTION_UNRESOLVED = "agent_action_unresolved"

# Outcome, one per terminal Run status
RUN_ENDED = {
    "completed": "agent_run_completed",
    "failed": "agent_run_failed",
    "cancelled": "agent_run_cancelled",
    "expired": "agent_run_expired",
}

# The events a worker that holds the lease writes about the lease itself. The newest of these
# says whether anyone holds it: a release means nobody does.
SESSION_EVENTS = frozenset(
    {SESSION_STARTED, SESSION_CONTINUED, SESSION_RECOVERED, SESSION_RELEASED}
)

TERMINAL_RUN_STATUSES = frozenset({"completed", "failed", "cancelled", "expired"})
TERMINAL_ACTION_STATUSES = frozenset({"completed", "failed", "cancelled", "expired"})
ACTIVE_EPOCH_STATES = frozenset({"reserved", "running"})

# Reason codes (the ledger's ``reason_code`` detail): machine-readable, never exception text.
REASON_LEASE_EXPIRED = "lease_expired"
REASON_OUTCOME_UNKNOWN = "outcome_unknown"
REASON_MAX_TURNS = "max_turns"
REASON_EMPTY_REPLY = "empty_reply"
REASON_REPLY_CUT_OFF = "reply_cut_off"
REASON_REPLY_BROKEN = "reply_broken"
REASON_REPLY_WITHHELD = "reply_withheld"
REASON_MODEL_AWAY = "model_away"
REASON_BILLING_AWAY = "billing_away"
REASON_INTERNAL_ERROR = "internal_error"
REASON_WORKER_LOST = "worker_lost"
REASON_RUN_FAILED = "run_failed"
REASON_CANCELLED = "cancelled"
REASON_EXPIRED = "expired"
# A coding Run whose system message, task, request and newest exchange no longer fit the model's
# window ends with this code, and no call is sent (spec 016 phase 3, INV-COD-13).
REASON_CONTEXT_EXHAUSTED = "context_exhausted"
# A coding Run that went in circles: its last steps made only calls that had been made, with the
# same results, and it was stopped (spec 016, INV-COD-54).
REASON_LOOPING = "looping"
# A coding Run that changed its workspace, and whose change the project's own tests do not bear out
# (spec 016, INV-COD-42).
REASON_UNVERIFIED = "unverified"
# A coding Run whose change the platform could not check: the project's tests did not start, or
# nobody heard how they did, also at the second try. It says nothing of the work.
REASON_CHECK_UNAVAILABLE = "check_unavailable"

# The coding tool (spec 016, data-model.md "Proposed ledger vocabulary"). A coding Action's facts
# are recorded in the transaction that gives it its terminal status; a session's opening and
# closing are reported by the sandbox service. No detail holds a command, a path, file content,
# output or an error text (INV-COD-10).
# The platform's own question before a Run may end, what there is to check (INV-COD-41), is an Action
# too. No Assistant declares its name, so a model's call of it is refused like that of any function
# that is not declared; the dot in it is one that no provider takes in a function's name.
CODING_CHECK = "coding.check"
CODING_TOOL_NAMES = frozenset({"terminal", "file_editor", CODING_CHECK})
CODING_CALL_FINISHED = "coding_call_finished"
CODING_SESSION_OPENED = "coding_session_opened"
CODING_SESSION_CLOSED = "coding_session_closed"
# What a coding Run asks outside its session (T141): the platform's web tools and the tools of
# MCP servers, which its Assistant has only when the owner switched them on.
MCP_CALL = "mcp_call"
CODING_OUTSIDE_OPERATIONS = frozenset(
    {"web_search", "web_read", "web_scroll", "web_find", MCP_CALL}
)
# The calls of ``invoke_skill`` and ``task_tracker`` (INV-COD-52, INV-COD-53), by the operation
# that the engine keeps for each: a skill read through the session, and the task list that Core
# keeps itself. Neither changes the workspace, so neither waits for a yes.
CODING_ENGINE_OPERATIONS = {"invoke_skill": "skill", "task_tracker": "tasks"}
CODING_OPERATIONS = (
    frozenset(
        {
            "command",
            "input",
            "reset",
            "view",
            "create",
            "str_replace",
            "insert",
            "undo_edit",
            # The platform's own two calls before a Run may end (INV-COD-41): what there is to
            # check (``coding.check``), and the run of the project's tests (``terminal``), whose
            # exit code says whether the work passed.
            "plan",
            "check",
        }
    )
    | CODING_OUTSIDE_OPERATIONS
    | frozenset(CODING_ENGINE_OPERATIONS.values())
)
# ``declined`` and ``expired``: an approve-mode call that its owner declined, or that nobody
# decided in time, and that never ran (INV-COD-27).
CODING_OUTCOMES = frozenset(
    {"ok", "refused", "running", "failed", "declined", "expired"}
)
# The modes that a session enforces (an approve-mode call runs in a build session, once approved).
CODING_MODES = frozenset({"plan", "build"})
# The owner's decision on an approve-mode call (INV-COD-27): its outcome (``approved`` or
# ``declined``), the call's operation and tool, never its content.
CODING_CALL_DECIDED = "coding_call_decided"
# The owner's messages that a coding Run took in at a turn boundary (PI-20): the turn and
# how many, never their text; the messages themselves are the thread's, written with it.
CODING_STEERING_TAKEN = "coding_steering_taken"
# A session's network (phase 2b): none, its own socket of the egress proxy, or asked for and
# not available (the proxy could not open the socket).
CODING_NETWORK_STATES = frozenset({"none", "allowlist", "unavailable"})
# A session's git (phase 2c): none, fetch or push through its own socket of the git proxy, or
# asked for and not given (no binding, no link, no access, no proxy, no token).
CODING_GIT_STATES = frozenset({"none", "fetch", "push", "unavailable"})
# A push that the session made during a call (phase 2c), written by Core at the call's end.
CODING_PUSH_FINISHED = "coding_push_finished"
CODING_PUSH_OUTCOMES = frozenset({"pushed", "refused", "rejected", "failed"})
# An ``explore`` call (tasks T081, INV-COD-28), written at its end: its outcome, how many
# explorers it started and how many of them completed, never a task or a report.
CODING_EXPLORE = "explore"
CODING_EXPLORE_FINISHED = "coding_explore_finished"
CODING_EXPLORE_OUTCOMES = frozenset({"ok", "refused", "failed"})
CODING_EXPLORER_OUTCOMES = frozenset(
    {"completed", "failed", "timed_out", "cancelled", "unavailable"}
)
#: The most explorers that one call starts (``CODING_EXPLORERS`` is at most this).
CODING_EXPLORERS_MAX = 8
#: The most calls of one reply that run at the same time (``CODING_CALLS_TOGETHER`` is at most
#: this, INV-COD-44).
CODING_TOGETHER_MAX = 8
# Condensation of a coding Run's context (phase 3, INV-COD-12, INV-COD-13): a mask boundary
# moved, old whole exchanges were left out, or a summary was stored. No detail holds a text: the
# boundary and summary are message ids, the sizes are token counts, and a summary's digest is the
# event's evidence digest.
CONTEXT_MASKED = "context_masked"
CONTEXT_TRUNCATED = "context_truncated"
CONTEXT_SUMMARISED = "context_summarised"
CODING_CLOSE_REASONS = frozenset(
    {
        "run_ended",
        "attempt_superseded",
        "cancelled",
        "erasure",
        "idle",
        "lifetime",
        "limit",
        "sandbox_error",
        # Phase 2b: the admission now gives the session another network (the operator's
        # switch, owner gates or deny list changed); the next call opens a new session.
        "network_changed",
        # Phase 2c: the admission now gives the session another git (its level, binding,
        # link or socket changed); the next call opens a new session.
        "git_changed",
    }
)


def outside_operation(tools: Any, arguments: Any) -> Optional[str]:
    """What a call did outside the session of a coding Run, or None for any other call.

    ``tools`` is the Run's own snapshot, ``arguments`` what the call's Action holds: the engine
    keeps the operation of such a call there and nothing else. For a Run without the coding tool
    the same tools are what they always were.
    """
    if not isinstance(arguments, dict) or set(arguments) != {"operation"}:
        return None
    operation = arguments["operation"]
    if not isinstance(operation, str) or operation not in CODING_OUTSIDE_OPERATIONS:
        return None
    declared = any(
        isinstance(tool, dict) and tool.get("type") == "coding"
        for tool in (tools if isinstance(tools, list) else ())
    )
    return operation if declared else None


def engine_operation(tool: Any, tools: Any, arguments: Any) -> Optional[str]:
    """The operation of a call of ``invoke_skill`` or ``task_tracker`` that the engine made for
    a coding Run, or None for any other call: another Run's function of one of these names, and
    a coding Run's where its Assistant has its own, are its client's as before."""
    expected = CODING_ENGINE_OPERATIONS.get(tool) if isinstance(tool, str) else None
    if expected is None or arguments != {"operation": expected}:
        return None
    declared = any(
        isinstance(entry, dict) and entry.get("type") == "coding"
        for entry in (tools if isinstance(tools, list) else ())
    )
    return expected if declared else None
