"""The security headers of Core's answers to browsers.

Every answer carries ``X-Content-Type-Options: nosniff`` and ``Referrer-Policy: same-origin``,
unless its route states its own. No framing rule is added: an application may show a file of
Core's, or a watched computer, in a frame of its own page.

HTTPS only (HTTP Strict Transport Security, RFC 6797): a browser that reached Core over HTTPS keeps
using HTTPS for this host for ``HSTS_MAX_AGE`` seconds, or ``DEFAULT_MAX_AGE`` where the operator
sets none. Digits are sent; an empty value, or anything else, sends no header; ``0`` tells browsers
to forget an earlier value. It asks for neither ``preload`` nor ``includeSubDomains``, which bind
names that Core does not serve. Core cannot see whether a caller reached it over HTTPS (the proxies
in front of it speak plain HTTP to it) and need not: a browser ignores the header on a plain HTTP
answer, so a Core without HTTPS works as it did.
"""

from __future__ import annotations

import logging
import os
from typing import Dict, Optional

from fastapi import FastAPI, Request
from starlette.datastructures import MutableHeaders
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

HSTS = "Strict-Transport-Security"
#: Five minutes, the usual first step: a host that also serves something over plain HTTP is soon
#: free again. The operator raises it, or turns it off with an empty value.
DEFAULT_MAX_AGE = "300"
#: A route may state its own value of these (a file that is shown sets its own policy).
DEFAULTS = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin"}


def hsts_value(max_age: str) -> Optional[str]:
    """The header for the configured max-age, or None to send none."""
    if not max_age:
        return None
    if not (max_age.isascii() and max_age.isdigit()):
        logger.warning(
            "HSTS_MAX_AGE is not a number of seconds, so no %s header is sent", HSTS
        )
        return None
    return f"max-age={max_age}"


class SecurityHeadersMiddleware:
    """Pure ASGI: the headers on every answer that passes through it."""

    def __init__(self, app: ASGIApp, fixed: Dict[str, str]) -> None:
        self.app = app
        self.fixed = fixed

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_marked(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in DEFAULTS.items():
                    headers.setdefault(name, value)
                for name, value in self.fixed.items():
                    headers[name] = value
            await send(message)

        await self.app(scope, receive, send_marked)


def protect(app: FastAPI) -> None:
    """Put the security headers on every answer of the application.

    Call it after the other middlewares are added, so that it is around them.
    """
    max_age = hsts_value(os.getenv("HSTS_MAX_AGE", DEFAULT_MAX_AGE))
    fixed = {HSTS: max_age} if max_age else {}

    async def failed(request: Request, error: Exception) -> PlainTextResponse:
        # Starlette answers an unhandled failure outside every middleware: the same
        # answer as its own, with the headers.
        return PlainTextResponse(
            "Internal Server Error", status_code=500, headers={**DEFAULTS, **fixed}
        )

    app.add_middleware(SecurityHeadersMiddleware, fixed=fixed)
    app.add_exception_handler(Exception, failed)
