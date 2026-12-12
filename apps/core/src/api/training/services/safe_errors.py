# src/api/training/services/safe_errors.py
"""Fixed words for training failures that nobody planned (INV-ARC-03, constitution principle V).

What a client, a stored job or a stored dataset says about an unplanned failure is one of these
texts and nothing else; the exception goes to the log with its traceback, because its text can
carry a database error, a host, a credential or another tenant's identifier. A failure raised on
purpose, with words written for the person who reads them (a dataset that is not valid JSON), is a
``SafeError`` or an ``HTTPException``: ``public_text`` passes those words on.

The training image ships ``src/api/training`` only, so this module is the training application's
own copy of ``src/api/entities_api/utilities/safe_errors.py`` and imports nothing from the API
package.
"""

from __future__ import annotations

from fastapi import HTTPException
from projectdavid_common import UtilsInterface

logging_utility = UtilsInterface.LoggingUtility()

INTERNAL_ERROR = "Internal server error"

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
    another exception. ``public_text`` hands ``public_message`` to the caller.
    """

    def __init__(self, public_message: str):
        super().__init__(public_message)
        self.public_message = public_message


def public_text(exc: BaseException, fixed: str) -> str:
    """The words ``exc`` may show a caller: its own when it was raised for that, else ``fixed``."""
    if isinstance(exc, SafeError):
        return exc.public_message
    if isinstance(exc, HTTPException) and isinstance(exc.detail, str):
        return exc.detail
    return fixed
