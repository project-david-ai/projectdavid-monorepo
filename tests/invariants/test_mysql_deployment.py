"""What a deployment reads of its database, on a real MySQL server: INV-ARC-21.

``tools/deploy/core-production.py`` decides from these answers whether the release before could go
on with a database that a later one has migrated. In a deployment they come from the ``mysql``
program of the database's container; here the same statements go to the server of this run.
"""

import importlib.util
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

pytestmark = pytest.mark.mysql

TABLES = (
    """CREATE TABLE owners (id VARCHAR(20) PRIMARY KEY, name VARCHAR(40) NULL)""",
    """CREATE TABLE agents (
        id INT AUTO_INCREMENT PRIMARY KEY,
        owner VARCHAR(20) COLLATE utf8mb4_bin NOT NULL,
        name VARCHAR(40) COLLATE utf8mb4_unicode_ci NULL,
        nick VARCHAR(40) NULL,
        tools JSON NULL,
        picture BLOB NULL,
        price DECIMAL(10, 4) NOT NULL DEFAULT 0,
        state ENUM('open', 'closed') NOT NULL DEFAULT 'open',
        CONSTRAINT price_is_no_debt CHECK (price >= 0))""",
    "INSERT INTO owners VALUES ('o1', 'Ada'), ('o2', NULL)",
    """INSERT INTO agents (owner, name, tools, picture, price) VALUES
        ('o1', 'one', '{"a": 1}', x'00ff', 1.5), ('o2', NULL, NULL, NULL, 0), ('o2', '', '[]', '', 2)""",
)


class Database:
    """A database of one test, the deployment's program with its statements sent there, and what that
    reads of it."""

    def __init__(self, server, host):
        self.host, self.name = host, f"{server.name}_{uuid.uuid4().hex[:6]}"
        self.engine = create_engine(
            server.url.set(database=None), isolation_level="AUTOCOMMIT", poolclass=NullPool
        )
        host.query = self.query
        self.run(f"CREATE DATABASE `{self.name}` CHARACTER SET utf8mb4")

    def run(self, *statements, database=None):
        with self.engine.connect() as connection:
            if database:
                connection.exec_driver_sql(f"USE `{database}`")
            for statement in statements:
                answer = connection.exec_driver_sql(statement)
            return answer.fetchall() if answer.returns_rows else []

    def query(self, _cid, database, statement):
        """The rows as the ``mysql`` program prints them."""
        return [
            ["NULL" if value is None else str(value) for value in row]
            for row in self.run(statement, database=database)
        ]

    def shape(self, name=None):
        return self.host.shape("", name or self.name)

    def contents(self, known, name=None):
        return self.host.contents("", name or self.name, known)


@pytest.fixture
def database(mysql_database, code_root):
    program = code_root / "tools/deploy/core-production.py"
    spec = importlib.util.spec_from_file_location("core_production", program)
    host = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(host)
    found = Database(mysql_database, host)
    try:
        found.run(*TABLES, database=found.name)
        yield found
    finally:
        found.run(f"DROP DATABASE `{found.name}`")
        found.engine.dispose()


@pytest.mark.invariant("INV-ARC-21")
@pytest.mark.parametrize(
    "change, fits",
    [
        ("ALTER TABLE agents ADD COLUMN note TEXT NULL", True),
        ("ALTER TABLE agents ADD COLUMN note VARCHAR(9) NOT NULL DEFAULT 'x'", True),
        ("ALTER TABLE agents ADD COLUMN made DATETIME NOT NULL DEFAULT (NOW())", True),
        ("CREATE INDEX by_name ON agents (name)", True),
        (
            "CREATE TABLE notes (id INT PRIMARY KEY, agent INT, "
            "FOREIGN KEY (agent) REFERENCES agents (id) ON DELETE CASCADE)",
            True,
        ),
        ("CREATE TABLE notes (agent INT UNIQUE, CONSTRAINT few CHECK (agent < 9))", True),
        # Each of these is in the way of a program that knows nothing of it.
        ("CREATE TABLE notes (agent INT, FOREIGN KEY (agent) REFERENCES agents (id))", False),
        ("ALTER TABLE agents ADD COLUMN note VARCHAR(9) NOT NULL", False),
        ("ALTER TABLE agents DROP COLUMN name", False),
        ("ALTER TABLE agents RENAME COLUMN name TO title", False),
        ("ALTER TABLE agents MODIFY name VARCHAR(9) NULL", False),
        ("ALTER TABLE agents MODIFY name VARCHAR(40) NULL", False),  # another collation
        ("ALTER TABLE agents MODIFY name VARCHAR(40) COLLATE utf8mb4_unicode_ci NOT NULL", False),
        ("ALTER TABLE agents MODIFY state ENUM('open', 'closed', 'lost') NOT NULL", False),
        ("ALTER TABLE agents ADD CONSTRAINT one UNIQUE (owner, price)", False),
        ("ALTER TABLE agents ADD CONSTRAINT named CHECK (price < 9)", False),
        ("ALTER TABLE agents DROP CHECK price_is_no_debt", False),
        (
            "ALTER TABLE agents ADD CONSTRAINT of_one FOREIGN KEY (name) REFERENCES names (id)",
            False,
        ),
        ("CREATE TRIGGER changed BEFORE INSERT ON agents FOR EACH ROW SET NEW.price = 1", False),
        ("DROP TABLE owners", False),
    ],
)
def test_a_change_of_the_tables_that_the_release_before_goes_on_with(database, change, fits):
    if "names (id)" in change:
        database.run(
            "CREATE TABLE names (id VARCHAR(40) COLLATE utf8mb4_unicode_ci PRIMARY KEY)",
            "INSERT INTO names VALUES ('one'), ('')",
            database=database.name,
        )
    if "MODIFY name" in change and "NOT NULL" in change:
        database.run("UPDATE agents SET name = '' WHERE name IS NULL", database=database.name)
    before = database.shape()
    database.run(change, database=database.name)
    assert database.host.only_adds(before, database.shape()) is fits


@pytest.mark.invariant("INV-ARC-21")
@pytest.mark.parametrize(
    "change, same",
    [
        ("ALTER TABLE agents ADD COLUMN note VARCHAR(9) NOT NULL DEFAULT 'x'", True),
        ("UPDATE agents SET name = 'one' WHERE name = 'one'", True),
        ("UPDATE agents SET name = '' WHERE name IS NULL", False),
        ("UPDATE agents SET name = 'One' WHERE name = 'one'", False),
        ("UPDATE agents SET nick = name, name = NULL WHERE id = 1", False),
        ("UPDATE agents SET tools = JSON_SET(tools, '$.a', 2) WHERE id = 1", False),
        ("UPDATE agents SET picture = x'00fe' WHERE id = 1", False),
        ("UPDATE agents SET price = price + 0.0001 WHERE id = 1", False),
        ("UPDATE agents SET owner = IF(id = 1, 'o2', 'o1') WHERE id < 3", False),
        ("DELETE FROM owners WHERE id = 'o2'", False),
        ("INSERT INTO owners VALUES ('o3', NULL)", False),
    ],
)
def test_a_change_of_what_stands_in_the_tables_is_seen(database, change, same):
    known = database.shape()
    before = database.contents(known)
    assert [row[:2] for row in before] == [["agents", "3"], ["owners", "2"]]
    database.run(change, database=database.name)
    assert (database.contents(known) == before) is same


@pytest.mark.invariant("INV-ARC-21")
def test_the_platforms_own_tables_can_be_read_this_way(database, mysql_database):
    known = database.shape(mysql_database.name)
    tables = {row[0] for row in database.contents(known, mysql_database.name)}
    assert {"users", "runs", "messages"} <= tables and "alembic_version" not in tables
    assert database.host.only_adds(known, database.shape(mysql_database.name))
    assert database.host.revision_in("", mysql_database.name)
