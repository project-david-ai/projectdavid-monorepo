# src/api/entities_api/daemons/coding_tool_names_audit.py
"""List the Assistants whose own functions are named ``terminal`` or ``file_editor``
(specs/016-coding-agent, task T026, risk R1).

The coding tool makes ``terminal`` and ``file_editor`` names of the platform. From then on the tool
gate refuses a function of either name on a Run that does not declare the coding tool, with a
text that names the cause, instead of handing the call to the tenant's client; and an Assistant
that declares the coding tool cannot also have a function of either name. An operator runs this
program before deploying the coding tool, to see which Assistants a tenant would have to rename a
function of. It finds two kinds:

* ``function``  an Assistant has its own function named ``terminal`` or ``file_editor``;
* ``soft_deleted`` the same, on an Assistant that is soft-deleted (no new Run can use it).

It only reads: there is no ``--apply``, it never changes a row, and it prints Assistant ids, owners
and the name, never the function's description or parameters (a tenant's text).
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from typing import Any, Iterator, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.models.models import Assistant

CODING_TOOL_NAMES = ("terminal", "file_editor")
DEFAULT_BATCH_SIZE = 1000


@dataclass(frozen=True)
class Finding:
    kind: str  # function | soft_deleted
    assistant_id: str
    owner_id: Optional[str]
    name: str
    declares_coding: bool


def function_names(tools: Any) -> List[str]:
    """The names of the Assistant's own functions that the coding tool takes."""
    found = []
    for tool in tools if isinstance(tools, (list, tuple)) else ():
        if not isinstance(tool, dict) or tool.get("type") != "function":
            continue
        function = tool.get("function")
        name = function.get("name") if isinstance(function, dict) else tool.get("name")
        if isinstance(name, str) and name in CODING_TOOL_NAMES and name not in found:
            found.append(name)
    return found


def _declares_coding(tools: Any) -> bool:
    return any(
        isinstance(tool, dict) and tool.get("type") == "coding"
        for tool in (tools if isinstance(tools, (list, tuple)) else ())
    )


def _assistants(db: Session, *, batch_size: int) -> Iterator[Assistant]:
    """Every Assistant, in id order, one batch at a time."""
    last = ""
    while True:
        batch = (
            db.execute(
                select(Assistant)
                .where(Assistant.id > last)
                .order_by(Assistant.id)
                .limit(batch_size)
            )
            .scalars()
            .all()
        )
        if not batch:
            return
        yield from batch
        last = batch[-1].id
        db.expunge_all()


def scan(db: Session, *, batch_size: int = DEFAULT_BATCH_SIZE) -> List[Finding]:
    """The findings among the Assistants of the database, read only."""
    findings: List[Finding] = []
    for assistant in _assistants(db, batch_size=batch_size):
        tools = assistant.tool_configs
        kind = "soft_deleted" if assistant.deleted_at is not None else "function"
        for name in function_names(tools):
            findings.append(
                Finding(
                    kind,
                    assistant.id,
                    assistant.owner_id,
                    name,
                    _declares_coding(tools),
                )
            )
    return findings


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    args = parser.parse_args(argv)
    if args.batch_size <= 0:
        parser.error("--batch-size must be positive")

    with SessionLocal() as db:
        found = scan(db, batch_size=args.batch_size)
    print("MODE: READ ONLY")
    print(f"FINDINGS: {len(found)}")
    for item in found:
        print(
            f"FINDING kind={item.kind} assistant={item.assistant_id} "
            f"owner={item.owner_id} name={item.name} "
            f"declares_coding={'yes' if item.declares_coding else 'no'}"
        )
    print("READ ONLY COMPLETE - NO CHANGES")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
