# src/api/entities_api/db/isolation.py
"""The isolation level of a transaction that waits for a row lock and then decides."""

from sqlalchemy import text
from sqlalchemy.orm import Session


def read_committed(db: Session) -> None:
    """Let the transaction that begins now read, at each statement, what is committed.

    MySQL's default, REPEATABLE READ, fails a transaction that takes a row lock and then
    decides from other rows, in two ways. Its plain reads keep showing the rows as they were at
    its first one, before it waited for the lock. And a locking read that finds no row locks
    the gap where the row would be: two transactions that both find nothing refuse each other's
    insert, and one of them is ended (error 1213).

    Call it before the transaction's first statement; MySQL refuses it later. It holds for this
    one transaction. Another database keeps its default. A MySQL server whose binary log is set
    to statements refuses a write at this level; row-based (the default) and mixed do not.
    """
    if db.get_bind().dialect.name == "mysql":
        db.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))
