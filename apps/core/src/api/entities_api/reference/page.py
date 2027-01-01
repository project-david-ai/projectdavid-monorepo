"""The reference as a page: one file with its styles, its program and its pictures in it.

It asks for nothing but the description of the API that is served beside it, so it is the same in
every deployment, and its policy lets nothing else load or run.
"""

from __future__ import annotations

import base64
import hashlib
from functools import lru_cache
from typing import Any, Dict, Tuple

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse

from src.api.entities_api.reference.describe import PAGE
from src.api.entities_api.reference.words import FOLDER

#: Where a second page of the same description stood. Its address still leads to the reference.
FORMER = "/altredoc"


def _data(name: str, kind: str) -> str:
    """A file as an address that holds it."""
    held = base64.b64encode((FOLDER / name).read_bytes()).decode("ascii")
    return f"data:{kind};base64,{held}"


def _filled(name: str, **given: str) -> str:
    text = (FOLDER / name).read_text(encoding="utf-8")
    for mark, value in given.items():
        text = text.replace("{{%s}}" % mark, value)
    return text


def _only(text: str) -> str:
    """The source that lets this text run and no other."""
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return f"'sha256-{base64.b64encode(digest).decode('ascii')}'"


@lru_cache(maxsize=1)
def page() -> Tuple[str, Dict[str, str]]:
    """The page, and the headers that it is served with."""
    css = _filled("page.css", font=_data("dm-sans.woff2", "font/woff2"))
    js = _filled("page.js", icons=(FOLDER / "icons.json").read_text(encoding="utf-8"))
    html = _filled("page.html", css=css, js=js, emblem=_data("emblem.png", "image/png"))
    policy = (
        f"default-src 'none'; script-src {_only(js)}; style-src {_only(css)}; "
        "img-src data:; font-src data:; connect-src 'self'; base-uri 'none'; "
        "form-action 'none'; frame-ancestors 'none'"
    )
    return html, {
        "Content-Security-Policy": policy,
        "Cache-Control": "public, max-age=300",
    }


async def _reference(request: Request) -> HTMLResponse:
    html, headers = page()
    return HTMLResponse(html, headers=headers)


async def _former(request: Request) -> RedirectResponse:
    # Relative, so that it holds behind any prefix of a proxy.
    return RedirectResponse(PAGE.lstrip("/"))


def install(app: Any) -> None:
    """Serve the reference, as FastAPI adds its own pages: outside the description."""
    app.add_route(PAGE, _reference, include_in_schema=False)
    app.add_route(FORMER, _former, include_in_schema=False)
