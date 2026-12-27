"""What one ``file_search`` call may search (specs/008-knowledge, FR-017).

Each store that a call searches costs a query of the vector database, and each embedding model
among them a turn of the worker's one encoder slot, for one price: the number is bounded where
an Assistant or a Run is written and where the tool runs.
"""

from __future__ import annotations

import os
from typing import Any

from fastapi import HTTPException

DEFAULT_MAX_STORES = 10
TEXT_TOO_MANY_STORES = "A file search takes at most {limit} vector stores."


def max_searched_stores() -> int:
    value = os.getenv("FILE_SEARCH_MAX_STORES", "").strip()
    return int(value) if value.isdigit() and int(value) > 0 else DEFAULT_MAX_STORES


def too_many_stores(store_ids: Any) -> bool:
    return (
        isinstance(store_ids, (list, tuple))
        and len({str(store_id) for store_id in store_ids if store_id})
        > max_searched_stores()
    )


def refuse_too_many_stores(tool_resources: Any) -> None:
    """422 for ``tool_resources`` that name more stores than a search takes."""
    file_search = (
        tool_resources.get("file_search")
        if isinstance(tool_resources, dict)
        else None
    )
    if isinstance(file_search, dict) and too_many_stores(
        file_search.get("vector_store_ids")
    ):
        raise HTTPException(
            status_code=422,
            detail=TEXT_TOO_MANY_STORES.format(limit=max_searched_stores()),
        )
