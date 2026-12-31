"""A real MySQL server, and two parties that meet in it (marker ``mysql``).

The rest of the suite runs on SQLite, which has no row locks: a second writer never waits there,
never reads an old snapshot, and is never ended by the database to break a circle of waits.
``test_mysql_*.py`` runs the same production code on MySQL, the platform's database.

It needs a server's address in ``INVARIANTS_MYSQL_URL``, for example
``mysql+pymysql://root:secret@127.0.0.1:3306``, of a user that may create a database and read
``performance_schema``. A run makes a database of its own there, with a random name, lets Core's
migrations build it, and drops it at the end. It touches no other one.

**A meeting.** Two parties do their work at the same time: the first one stops at one of its
points (behind each statement, and where each transaction begins), the second one runs until it
has ended or waits for a lock, and then the first one goes on. Nothing depends on luck:
``faults`` tries every point, each time in tables that keep no trace of the time before.

**What is right.** Transactions that lock what they decide on are as good as transactions one
after the other. So a meeting must leave exactly what is left when the two take turns: the same
two answers and the same rows, where the second party's work comes before one of the first one's
transactions, or behind the last. No test says what a writer should do in a race; the code's own
result without one says it. An error of the database is never right.
"""

from __future__ import annotations

import datetime
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextvars import ContextVar
from pathlib import Path

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

URL = "INVARIANTS_MYSQL_URL"
#: How long a party may be silent before the test gives up, in seconds.
PATIENCE = 30
#: The answers with which MySQL ends a statement because of somebody else's locks.
LOCK_WAIT_TIMEOUT, DEADLOCK = 1205, 1213


class Server:
    """A database of this run's own on the server at ``url``."""

    def __init__(self, url: str) -> None:
        self.url = make_url(url)
        self.name = f"invariants_{uuid.uuid4().hex[:12]}"
        self.address = self.url.set(database=self.name)
        self._admin = create_engine(
            self.url.set(database=None), isolation_level="AUTOCOMMIT", pool_size=2
        )
        self._tables: list = []

    def build(self, core: Path, sources: list) -> None:
        """Create the database as a deployment does: Core's migrations, from nothing.

        They run from a copy, in a process of their own: beside the originals a developer may
        keep a settings file that names a real database, and it would win.
        """
        with self._admin.connect() as db:
            db.execute(text(f"CREATE DATABASE `{self.name}` CHARACTER SET utf8mb4"))
        with tempfile.TemporaryDirectory(prefix="invariants-migrations-") as scratch:
            shutil.copytree(core / "migrations", Path(scratch) / "migrations")
            shutil.copy(core / "alembic.ini", scratch)
            done = subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "head"],
                cwd=scratch,
                env={
                    **os.environ,
                    "DATABASE_URL": self.address.render_as_string(hide_password=False),
                    "PYTHONPATH": os.pathsep.join(map(str, sources)),
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
                capture_output=True,
                text=True,
                timeout=300,
            )
        assert done.returncode == 0, done.stderr[-3000:]
        with self._admin.connect() as db:
            self._tables = [
                name
                for name in db.execute(
                    text(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema = :name"
                    ),
                    {"name": self.name},
                ).scalars()
                if name != "alembic_version"
            ]

    def drop(self) -> None:
        with self._admin.connect() as db:
            db.execute(text(f"DROP DATABASE IF EXISTS `{self.name}`"))
        self._admin.dispose()

    def _read(self, db) -> dict:
        db.execute(text(f"USE `{self.name}`"))
        used = " UNION ALL ".join(
            f"(SELECT '{name}' FROM `{name}` LIMIT 1)" for name in self._tables
        )
        return {
            name: [
                dict(row)
                for row in db.execute(text(f"SELECT * FROM `{name}`")).mappings()
            ]
            for name in db.execute(text(used)).scalars().all()
        }

    def holds(self, rows: dict) -> None:
        """Let the database hold ``rows`` and nothing else, and no trace of what it held.

        MySQL keeps a deleted or changed row until it purges it, some milliseconds later, and a
        search that meets such a row does not lock what it locks where there never was one. So a
        table that has changed is not emptied row by row: TRUNCATE makes it anew.
        """
        with self._admin.connect() as db:
            db.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
            now = self._read(db)
            for name in now:
                if now[name] != rows.get(name):
                    db.execute(text(f"TRUNCATE TABLE `{name}`"))
            db.execute(text("START TRANSACTION"))
            for name, part in rows.items():
                if part != now.get(name):
                    columns = ", ".join(f"`{column}`" for column in part[0])
                    values = ", ".join(f":{column}" for column in part[0])
                    db.execute(
                        text(f"INSERT INTO `{name}` ({columns}) VALUES ({values})"),
                        part,
                    )
            db.execute(text("COMMIT"))
            db.execute(text("SET FOREIGN_KEY_CHECKS = 1"))

    def rows(self) -> dict:
        """What is committed: the rows of every table that has any."""
        with self._admin.connect() as db:
            return self._read(db)

    def waiting(self) -> set:
        """The connections that wait for a row lock now."""
        with self._admin.connect() as db:
            return set(
                db.execute(
                    text(
                        "SELECT t.PROCESSLIST_ID FROM performance_schema.data_lock_waits w "
                        "JOIN performance_schema.threads t "
                        "ON t.THREAD_ID = w.REQUESTING_THREAD_ID"
                    )
                ).scalars()
            )


# --- two parties ------------------------------------------------------------------------------------

_party: ContextVar = ContextVar("mysql_party", default=None)


class Party:
    """One of the two: its work, in a thread of its own, and the points that it passes."""

    def __init__(self, work, *, stops_at=None) -> None:
        self.points: list = []  # what it did at each: "BEGIN", or the statement
        self.waited = False  # for a lock of the other party
        self.refusals: list = []  # the database's errors, also the ones Core handled
        self.answer = None  # what its caller sees
        self.connections: set = set()
        self.stopped, self.ended = threading.Event(), threading.Event()
        self._go = threading.Event()
        self._stops_at, self._other = stops_at, None
        self._work, self._open = work, 0
        self._thread = threading.Thread(target=self._runs, daemon=True)

    def _runs(self) -> None:
        _party.set(self)
        try:
            self._work()
            self.answer = "done"
        except BaseException as error:  # a cancelled task's too
            self.answer = _answer(error)
        finally:
            self.ended.set()

    def starts(self) -> None:
        self._thread.start()

    def goes_on(self, *, behind=None) -> None:
        """Leave the point. ``behind``: the other party waits for this one's locks, so it goes
        first once this transaction has ended, and nothing depends on who is faster then.
        """
        self._other = behind
        self._go.set()

    def ends(self) -> None:
        assert self.ended.wait(PATIENCE), f"stuck behind {self.points[-1:]}"
        self._thread.join()

    def begins(self, connection) -> None:
        self._open += 1
        if self._open > 1:
            return  # a second transaction beside an open one: no turn of its own
        if self._other is not None:
            other, self._other = self._other, None
            assert other.ended.wait(PATIENCE), "the other party never got its turn"
        self._passes("BEGIN")

    def closes(self, connection) -> None:
        self._open -= 1

    def sends(self, connection) -> None:
        self.connections.add(connection.connection.thread_id())

    def _passes(self, point: str) -> None:
        self.points.append(point)
        if len(self.points) == self._stops_at:
            self.stopped.set()
            assert self._go.wait(PATIENCE), "nobody let this party go on"


def _answer(error: BaseException) -> str:
    """A refusal as its caller sees it; an error of the database by its number."""
    seen = error
    while seen is not None:
        if isinstance(seen, DBAPIError):
            return f"database error {seen.orig.args[0]}"
        seen = seen.__cause__ or (
            None if seen.__suppress_context__ else seen.__context__
        )
    status = getattr(error, "status_code", None)
    return f"{type(error).__name__}{'' if status is None else f' {status}'}"


def watch(engine) -> None:
    """Tell the party that runs in a thread what it does on ``engine``."""

    def tells(name):
        def told(connection, *_):
            party = _party.get()
            if party is not None:
                getattr(party, name)(connection)

        return told

    def executed(connection, cursor, statement, *_):
        party = _party.get()
        if party is not None:
            party._passes(statement)

    def failed(context):
        party = _party.get()
        if party is not None and context.original_exception.args:
            party.refusals.append(context.original_exception.args[0])

    event.listen(engine, "begin", tells("begins"))
    event.listen(engine, "commit", tells("closes"))
    event.listen(engine, "rollback", tells("closes"))
    event.listen(engine, "before_cursor_execute", tells("sends"))
    event.listen(engine, "after_cursor_execute", executed)
    event.listen(engine, "handle_error", failed)


def meet(server: Server, first, second, point: int) -> tuple:
    """``second`` comes when ``first`` is at its point number ``point`` (from 1), or, if it ends
    before that, behind it. Returns both parties and whether they met."""
    one, two = Party(first, stops_at=point), Party(second)
    one.starts()
    while not (one.stopped.wait(0.0005) or one.ended.is_set()):
        pass
    met = one.stopped.is_set()
    two.starts()
    until = time.monotonic() + PATIENCE
    while not two.ended.wait(0.0005):
        if met and two.connections & server.waiting():
            two.waited = True
            break
        assert time.monotonic() < until, ("neither ended nor waits", two.points[-1:])
    one.goes_on(behind=two if two.waited else None)
    one.ends()
    two.ends()
    return one, two, met


# --- what they leave --------------------------------------------------------------------------------

#: The rows whose order matters, by the column that gives it, among the rows with the same other.
ORDERED = {
    "execution_events": ("id", "epoch_id"),
    "messages": ("sequence_no", "thread_id"),
}
#: Times, digests and keys, which differ from one run to the next: that they are there counts.
VOLATILE = re.compile(
    r"(_at|_us|digest|_hash|_sha256|_key|_payload)$|^(prefix|fingerprint)$"
)
CHECKPOINT = re.compile(r'("checkpoint_id": "\d+\.\d+\.)(\d+)')
#: A moment that Core writes into a JSON column.
MOMENT = re.compile(r'("conversation_deleted_at": )\d+')
#: What else names a row: the next event of a chain holds this one's digest.
ALSO_NAMES = ("record_digest",)


def contents(rows: dict, keys: dict, before: dict) -> tuple:
    """``rows`` of a database, without what differs from one run to the next.

    A row that was not there ``before`` is named by what it holds instead of by its id, wherever
    the id is written. ``keys`` gives each table's primary key.
    """

    def ids(table, row) -> list:
        named = [row.get(column) for column in (*keys[table], *ALSO_NAMES)]
        return [value for value in named if isinstance(value, str)]

    old = {
        name
        for table, part in before.items()
        for row in part
        for name in ids(table, row)
    }
    new = {
        name: (table, place)
        for table, part in rows.items()
        for place, row in enumerate(part)
        for name in ids(table, row)
        if name not in old
    }
    written = re.compile("|".join(map(re.escape, sorted(new, reverse=True))) or r"(?!)")
    numbers = [row["sequence_no"] for row in rows.get("messages", ())]

    def reaches(found) -> str:
        """A checkpoint names the last message before it by its number, which only counts up."""
        return (
            f"{found[1]}{sum(number <= int(found[2]) for number in numbers)} messages"
        )

    def place_of(table, row) -> dict:
        if table not in ORDERED:
            return {}
        order, among = ORDERED[table]
        earlier = [
            other
            for other in rows[table]
            if other[among] == row[among] and other[order] < row[order]
        ]
        return {order: None, "place": len(earlier)}

    def said(table, row, name) -> str:
        own = keys[table] if len(keys[table]) == 1 else []
        out = []
        for column, value in sorted({**row, **place_of(table, row)}.items()):
            if value is None or column in own or column in ALSO_NAMES:
                continue
            told = value
            if isinstance(value, str):
                told = MOMENT.sub(r"\1set", CHECKPOINT.sub(reaches, value))
                told = written.sub(lambda found: f"<{name[new[found[0]]]}>", told)
            if told == value and (
                VOLATILE.search(column) or isinstance(value, datetime.date)
            ):
                told = "set"
            out.append(f"{column}={told}")
        return f"{table}: " + ", ".join(out)

    name = {where: where[0] for where in new.values()}
    for _ in range(4):  # as far as one new row can name the next
        name = {
            (table, place): "new "
            + hashlib.sha256(
                said(table, rows[table][place], name).encode()
            ).hexdigest()[:8]
            for table, place in name
        }
    return tuple(
        sorted(
            f"[{name.get((table, place)) or ids(table, row)[:1]}] {said(table, row, name)}"
            for table, part in rows.items()
            for place, row in enumerate(part)
        )
    )


def faults(server: Server, keys: dict, pair: tuple, again, *, alike=False) -> list:
    """Let the two of ``pair`` meet at every point of each one's work: what went wrong.

    The database holds what the two find; ``again`` puts back, before each meeting, what they
    keep in memory. A meeting is right when it leaves what one of their turns leaves. Of two
    that do the same (``alike``) it does not matter which one stops, so only the first does.
    """
    before = server.rows()
    server.holds({})  # nor a trace of how the two came to what they find
    turns, met = set(), []
    for turned in (False,) if alike else (False, True):
        point, meets = 0, True
        while meets:
            point += 1
            server.holds(before)
            again()
            first, second, meets = meet(
                server, *(reversed(pair) if turned else pair), point
            )
            parties = (second, first) if turned else (first, second)
            left = (
                tuple(party.answer for party in parties),
                contents(server.rows(), keys, before),
            )
            refused = sorted(
                {DEADLOCK, LOCK_WAIT_TIMEOUT} & {*first.refusals, *second.refusals}
            )
            where = first.points[point - 1] if meets else "BEGIN"
            if where != "BEGIN":
                met.append((turned, point, where, left, refused))
            elif refused or any("database error" in answer for answer in left[0]):
                return [f"one after the other: answers {left[0]}, refused {refused}"]
            else:
                turns.add(left)
    assert met, "the two never met"
    wrong = []
    for turned, point, where, (answers, rows), refused in met:
        if refused or (answers, rows) not in turns:
            _, nearest = min(turns, key=lambda turn: len({*turn[1]} ^ {*rows}))
            lines = [
                f"  {'+' if line in rows else '-'} {line}"
                for line in sorted({*rows} ^ {*nearest})
            ]
            wrong.append(
                f"the {'second' if turned else 'first'} one at its point {point}, "
                f"{' '.join(where.split())[:120]!r}: answers {answers}, "
                f"refused {refused}\n" + "\n".join(lines)
            )
    return wrong
