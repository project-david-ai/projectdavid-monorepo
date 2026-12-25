"""Work of which the log holds no content.

Which page a Run opens and what it searches for is content, and so is all that a coding Run asks
and is told (spec 016, INV-COD-10). Libraries write lines of their own: httpx one for every request
with its whole address, the MCP client one for an answer that it cannot read, with a part of it. And
the text of a failure can quote the call that failed. While ``content_free`` lasts, those libraries
write nothing, and a failure is named by its class (``loggable``).

It must not last across a ``yield``: what it sets belongs to the task that runs it.

An owner can have put a key into the address of their MCP server, in its path or in its query. What
is logged of a request to such a server names it by its origin, whether ``content_free`` lasts or
not (``name_origins``): the lines of the MCP client and of its HTTP library, and Core's own line of
a call that failed, with the text of the failure.
"""

from __future__ import annotations

import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

_LIBRARIES = (
    "httpx",
    "mcp.client.session",
    "mcp.client.streamable_http",
    "mcp.shared.jsonrpc_dispatcher",
)

_content_free: ContextVar[bool] = ContextVar("content_free", default=False)


def is_content_free() -> bool:
    return _content_free.get()


def loggable(failure: BaseException) -> str:
    """What a log line says of a failure."""
    return type(failure).__name__ if is_content_free() else str(failure)


@contextmanager
def content_free() -> Iterator[None]:
    """While it lasts, no log line holds the content of this task or of a task that it starts."""
    token = _content_free.set(True)
    try:
        yield
    finally:
        _content_free.reset(token)


_ADDRESS = re.compile(r"""(https?://[^\s/?#"'<>]+)[/?#][^\s"'<>]*""", re.IGNORECASE)


def name_origins(record: logging.LogRecord) -> bool:
    """A filter of loggers: each address in a line is cut down to its origin."""
    record.msg, record.args = _ADDRESS.sub(r"\1", record.getMessage()), None
    if record.exc_info:
        told = logging.Formatter().formatException(record.exc_info)
        record.exc_text = _ADDRESS.sub(r"\1", told)
    return True


for _library in _LIBRARIES:
    logging.getLogger(_library).addFilter(lambda _record: not is_content_free())
for _client in ("httpx2", "mcp.client.streamable_http"):
    logging.getLogger(_client).addFilter(name_origins)
