"""Run metadata that belongs to the engine and cannot be written by a client.

``Run.meta_data`` is a field a client fills when it creates or changes a Run. The engine keeps
its own bookkeeping in the same field: who owns a delegated child Run, which scratchpad it
shares with its parent, where it sits in a delegation tree, which model it was delegated. The
engine reads those entries back as facts. A key a client can write is not a fact, so the
engine's keys are reserved: a client that names one is refused (the same answer as for the
reserved message metadata, INV-CNV-06), and the engine takes the identity of a Run from the
Run row, never from this field (constitution XI).

The same holds for the Run columns that the engine counts against a limit (``current_turn``,
INV-AUT-14): a client that could write the counter could move its own limit.

The engine itself writes through the internal entry points (``NativeExecutionService``), which
carry no caller identity; the user-facing entry points (the Run routes) always do.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

# Written by the engine when it delegates work to a child Run, or when a Run starts. Read by
# the engine as its own bookkeeping. Never a client field.
#: Who executes the Run now and when it was last seen (``services/run_claim.py``, INV-RUN-13).
EXECUTION_CLAIM_KEY = "execution_claim"
#: When the Run lost what its conversation had put into it, in Unix seconds
#: (``services/conversation_cleanup.py``, INV-RUN-24). Its owner reads it there.
CONVERSATION_DELETED_KEY = "conversation_deleted_at"

ENGINE_OWNED_RUN_METADATA: frozenset[str] = frozenset(
    {
        EXECUTION_CLAIM_KEY,
        CONVERSATION_DELETED_KEY,
        "batfish_owner_user_id",
        "scratch_pad_thread",
        "root_run_id",
        "parent_run_id",
        "parent_action_id",
        "delegated_model",
        # An explorer of a coding Run (spec 016 T081): its parent Run and the parent's call,
        # which give its calls a read-only session on the parent's workspace (INV-COD-28).
        "coding_explorer",
    }
)


# Run columns that the engine counts against a limit. A client that could write one could move its
# own limit (the harness's turn budget is counted against ``current_turn``), so a client write is
# refused; the engine's own writes carry no caller and are unchanged.
ENGINE_OWNED_RUN_FIELDS: frozenset[str] = frozenset({"current_turn"})


def reject_engine_owned_fields(fields: Any) -> None:
    """Refuse a client write that names a Run column the engine owns."""
    named = sorted(
        key for key in fields if isinstance(key, str) and key in ENGINE_OWNED_RUN_FIELDS
    )
    if named:
        raise HTTPException(
            status_code=422,
            detail="Run field set by the engine: " + ", ".join(named),
        )


def reject_cleared_metadata(fields: Any) -> None:
    """Refuse a client write that puts something else in the place of the whole object.

    A client's metadata is merged into what the Run has. A null instead of an object would take the
    engine's keys away without naming one, the claim of the request that executes the Run among
    them (INV-AUT-03, INV-RUN-13, GAP-254)."""
    if "meta_data" in fields and not isinstance(fields["meta_data"], dict):
        raise HTTPException(status_code=422, detail="meta_data must be an object.")


def reject_deleted_conversation(run: Any) -> None:
    """Refuse a client write to a Run that lost what its conversation had put into it: what the
    write would bring belongs to a conversation that its owner deleted (INV-RUN-24)."""
    meta = run.meta_data if isinstance(run.meta_data, dict) else {}
    if CONVERSATION_DELETED_KEY in meta:
        raise HTTPException(
            status_code=409, detail="The conversation of this Run was deleted."
        )


def reject_engine_owned_metadata(meta_data: Any) -> None:
    """Refuse a client write that names a key the engine owns."""
    if not isinstance(meta_data, dict):
        return
    named = sorted(
        key
        for key in meta_data
        if isinstance(key, str) and key in ENGINE_OWNED_RUN_METADATA
    )
    if named:
        raise HTTPException(
            status_code=422,
            detail="Reserved Run metadata: " + ", ".join(named),
        )
