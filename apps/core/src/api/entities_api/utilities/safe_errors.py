# src/api/entities_api/utilities/safe_errors.py
"""Fixed words for failures that nobody planned (INV-ARC-03, constitution principle V).

What a client, a stream frame, a tool result or a stored public field says about an unplanned
failure is one of these texts and nothing else. The exception itself goes to the log, with its
traceback and the ids that find it again, because its text can carry a database error, a host, a
credential or another tenant's identifier. Planned refusals (validation, ownership, quota) keep
their own authored words and do not come through here.

A failure that code raises on purpose, with words written for the person who reads them, is a
``SafeError`` (or an ``HTTPException``): ``public_text`` passes those words on and replaces the
text of every other exception with a fixed one.

The texts are short on purpose: ``RUN_FAILED`` is stored in ``Run.last_error``, which is 256
characters wide, so a text that fits cannot fail the write that precedes the ``failed``
transition.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import HTTPException
from projectdavid_common.validation import StatusEnum

from src.api.entities_api.services.logging_service import LoggingUtility

logging_utility = LoggingUtility()

INTERNAL_ERROR = "Internal server error"

# The width of Run.last_error (VARCHAR(256)): a longer text fails the write on MySQL in strict mode.
LAST_ERROR_WIDTH = 256

# Stored in Run.last_error (VARCHAR(256)) when the engine fails a run.
RUN_FAILED = (
    "The run failed because of an internal error. The details are in the server log."
)
# The error frame of a run stream and of the inference route.
STREAM_FAILED = (
    "Stream error: the run was stopped by an internal error. "
    "The details are in the server log."
)
# Stored in Run.last_error and sent as the error frame when a model turn ends with neither a
# reply nor a tool call, and no further one may be asked for: the Run has asked once more, or this
# was the last of its steps.
EMPTY_REPLY = (
    "The model finished its turn without an answer or a tool call. "
    "Try again, or choose another model."
)
# How a coding Run ends whose model's last call failed, stored in Run.last_error and sent as the error
# frame (INV-COD-36). No further try is left when the ones that a Run may make in a row did not help
# either, or when this was the last of its steps. First: the reply reached its limit of output tokens
# before it called a tool (INV-COD-39).
REPLY_CUT_OFF = (
    "The model reached its limit of output tokens before it finished a reply or a tool call, and no "
    "further try was left. Allow it more output tokens, ask for less at once, or choose another model."
)
# The reply broke off, or was no whole turn.
REPLY_BROKEN = (
    "The model's reply did not arrive whole or could not be read, and no further try was left. "
    "Try the task again, or choose another model."
)
# The model's provider says that it withheld the reply or a part of it.
REPLY_WITHHELD = (
    "The model's provider withheld its reply or a part of it, and no further try was left. "
    "Word the task in another way, or choose another model."
)
# Nothing of a reply came.
MODEL_AWAY = (
    "The model's service did not answer or was too busy, and no further try was left. "
    "Try the task again later, or choose another model."
)
# The platform's own billing service did not admit the call.
BILLING_AWAY = (
    "The platform's billing service did not answer, and no further try was left. The cause is neither "
    "the model nor the task. Try the task again later."
)
# How a coding Run ends that changed its workspace and could not show with the project's own tests
# that the change holds (INV-COD-42): as failed, and with one of these texts, never as completed.
UNVERIFIED = "Not verified: "
UNVERIFIED_FAILURES = (
    UNVERIFIED + "tests of the project fail that did not fail before this task."
)
UNVERIFIED_NO_NEW_TEST = (
    UNVERIFIED + "no test shows the change, and the reply does not say why."
)
UNVERIFIED_CHANGED_TESTS = (
    UNVERIFIED
    + "tests that this task changed fail in their earlier version, and the reply does "
    "not say why."
)
UNVERIFIED_NO_TESTS = UNVERIFIED + "no way to run tests was found in this project."
UNVERIFIED_NOT_RUN = UNVERIFIED + "the project's tests could not be run."
UNVERIFIED_MOVED = UNVERIFIED + "files changed while the project's tests ran."
UNVERIFIED_ENDED = (
    UNVERIFIED + "the coding session ended while the project's tests ran."
)
UNVERIFIED_NOT_APPROVED = (
    UNVERIFIED + "the run of the project's tests was not approved."
)
UNVERIFIED_UNAVAILABLE = (
    UNVERIFIED + "the platform could not run the project's tests in this session."
)
# Stored in Run.last_error when the harness closes an Agent Mode Run whose worker was lost
# (INV-HRN-05): the Run stopped being executed and nobody released it.
RUN_STALLED = (
    "The agent run stopped making progress and was closed. "
    "Start a new run in the thread to continue."
)
# The error frame of a stream whose Run is already executed by a live worker (INV-HRN-08).
RUN_ALREADY_EXECUTING = (
    "This run is already being executed by another worker. Try again in a moment."
)
# The error frame of a stream whose Run was taken over by a newer attempt (INV-HRN-08).
RUN_SUPERSEDED = (
    "This run is now executed by another worker, so this stream was closed."
)
# What the model is told about a tool call whose worker was lost before it recorded an
# outcome (INV-HRN-09): the tool may or may not have run, and it is never run again.
ACTION_OUTCOME_UNKNOWN = (
    "Error: this tool call was interrupted before its result was recorded, so its outcome "
    "is unknown. It may or may not have taken effect. Check the current state before you "
    "repeat it."
)
# Stored in Run.last_error when a coding Run's system message, task, request and newest exchange
# no longer fit the model's window: no call is sent (spec 016 phase 3, INV-COD-13).
CONTEXT_EXHAUSTED = "The conversation no longer fits the model's context."
# Stored in Run.last_error when a coding Run went in circles: its last steps made only calls that
# had been made, with the same results, and no further call is sent (spec 016, INV-COD-54).
TASK_LOOPING = "The task kept repeating the same steps without new results."
# What a tool tells the model and the user when it fails unexpectedly.
TOOL_FAILED = (
    "The tool failed because of an internal error. The details are in the server log."
)
# Stored on a training job or a dataset whose background work failed.
JOB_FAILED = (
    "The job failed because of an internal error. The details are in the server log."
)


def internal_error(
    operation: str,
    exc: BaseException,
    *,
    detail: str = INTERNAL_ERROR,
    status_code: int = 500,
) -> HTTPException:
    """Log ``exc`` with its traceback and return the error that says only ``detail``.

    Call it inside the ``except`` block that caught the exception and ``raise`` the result.
    """
    logging_utility.error("%s failed: %s", operation, exc, exc_info=exc)
    return HTTPException(status_code=status_code, detail=detail)


class SafeError(RuntimeError):
    """A failure raised on purpose, whose message was written for the caller to read.

    Raise it only with a literal or with words the code composes itself, never with the text of
    another exception. ``public_text`` hands ``public_message`` to the caller; every exception
    that is not a ``SafeError`` or an ``HTTPException`` has its text replaced.
    """

    def __init__(self, public_message: str):
        super().__init__(public_message)
        self.public_message = public_message


class InsufficientManagedCredit(SafeError):
    """A managed billing admission refusal, not a provider failure."""

    code = "insufficient_credit"

    def __init__(self):
        super().__init__(
            "Insufficient available credit for this request. Reduce maximum tokens or add credit."
        )


class OutputLimitExceeded(SafeError):
    """The model reached an output token limit before completing its response."""

    code = "output_limit_exceeded"

    def __init__(self):
        super().__init__(
            "The model reached its output token limit before completing the answer."
        )


class ContextWindowExceeded(SafeError):
    """The request exceeded the model's supported context window."""

    code = "context_window_exceeded"

    def __init__(self):
        super().__init__("This conversation exceeds the model's context window.")


class ProviderConfigError(SafeError):
    """Confirmed provider credential or configuration error."""

    code = "provider_config_error"

    def __init__(self):
        super().__init__(
            "Provider configuration error. Check your provider credential and model settings."
        )


TERMINAL_ERROR_CODES = frozenset(
    {
        "insufficient_credit",
        "output_limit_exceeded",
        "context_window_exceeded",
        "provider_config_error",
    }
)


def terminal_error_code(exc: BaseException) -> Optional[str]:
    """Return an allowlisted terminal error code without exposing raw exception text."""
    code = getattr(exc, "code", None)
    if isinstance(exc, SafeError) and code in TERMINAL_ERROR_CODES:
        return code
    text = str(exc).lower()
    if "(length)" in text or "max_output_tokens" in text or "max_tokens" in text:
        return "output_limit_exceeded"
    if "context_window" in text or "context window" in text or "model_length" in text:
        return "context_window_exceeded"
    return None


def public_text(exc: BaseException, fixed: str) -> str:
    """The words ``exc`` may show a caller: its own when it was raised for that, else ``fixed``.

    Authored words are a ``SafeError``'s message and the string detail of an ``HTTPException``
    (what the router that raised it already meant to send). The text of anything else (a
    database error, a provider error, a bug) is never returned.
    """
    if isinstance(exc, SafeError):
        return exc.public_message
    if isinstance(exc, HTTPException) and isinstance(exc.detail, str):
        return exc.detail
    return fixed


async def fail_run(
    native_exec: Any,
    run_id: str,
    last_error: str,
    *,
    incomplete_details: Optional[str] = None,
) -> None:
    """Say why a run failed, then fail it, whatever the first write does.

    ``last_error`` is a fixed text from this module or the words of a ``SafeError``, never the
    text of the exception that caused the failure: a field that every reader of the run sees
    must not carry database errors, hosts or other tenants' identifiers. The reason and the
    transition are two writes that do not depend on each other, so a reason that cannot be
    stored (a column too narrow, a database that refuses the update) cannot leave the run
    ``in_progress`` and its thread blocked. This function never raises.
    """
    fields: Dict[str, Any] = {"last_error": last_error[:LAST_ERROR_WIDTH]}
    if incomplete_details is not None:
        fields["incomplete_details"] = incomplete_details

    try:
        await native_exec.update_run_fields(run_id, **fields)
    except Exception as write_exc:
        logging_utility.warning(
            "Failed to write the error of run %s (non-fatal): %s", run_id, write_exc
        )

    try:
        await native_exec.update_run_status(run_id, StatusEnum.failed.value)
    except Exception as status_exc:
        logging_utility.warning(
            "Failed to move run %s to failed (non-fatal): %s", run_id, status_exc
        )
