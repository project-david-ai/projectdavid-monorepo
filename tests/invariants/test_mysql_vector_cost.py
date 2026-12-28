"""What one search and one upload read, on a MySQL server (spec 008, FR-017): the server counts
the rows of each table that they read, at two sizes of the same store. Core's SQL writers,
handlers and owner lock, an in-memory Qdrant."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
import sqlalchemy as sa

from vector_billing_support import (  # noqa: F401 (the fixtures are used by name)
    FILE,
    RAW,
    api,
    seed_native,
    sessions,
    vector_engine,
)

pytestmark = pytest.mark.mysql

COUNTS = sa.text(
    "SELECT OBJECT_NAME, COUNT_FETCH "
    "FROM performance_schema.table_io_waits_summary_by_table "
    "WHERE OBJECT_SCHEMA = DATABASE()"
)


def rows_read(engine, action):
    """The rows of each table that the server fetched while ``action`` ran."""

    def counts():
        with engine.connect() as connection:
            return {name: int(n) for name, n in connection.execute(COUNTS)}

    before = counts()
    action()
    after = counts()
    return {
        name: n - before.get(name, 0)
        for name, n in after.items()
        if n != before.get(name, 0)
    }


def fill(api, first, count):
    """Raw uploads, each of two points and with its own file record."""
    for number in range(first, first + count):
        body = dict(
            texts=["one", "two"],
            vectors=[[1.0, 0.0], [0.0, 1.0]],
            metadata=[{}, {}],
            file=dict(FILE, file_id=f"file-{number}", file_path=f"files/{number}"),
        )
        assert api.upload(body).status_code == 200


def files_of_the_owner(api, count):
    """Files that the owner stores and that the upload must not have to look at."""
    from src.api.entities_api.models.models import File

    later = datetime.utcnow() + timedelta(days=1)
    with api.sessions.begin() as db:
        for number in range(count):
            db.add(
                File(
                    id=f"kept-{number}",
                    user_id="owner",
                    filename="kept",
                    bytes=1,
                    purpose="assistants",
                    expires_at=None if number % 2 else later,
                )
            )


@pytest.mark.invariant("INV-KNW-22")
def test_what_a_search_and_an_upload_read_does_not_grow_with_the_store(
    api, vector_engine
):
    seed_native(api)  # one published file, which both sizes hold

    def search():
        assert len(api.search(top_k=5)) == 5

    def upload():
        assert api.upload(RAW).status_code == 200

    def measured():
        return rows_read(vector_engine, search), rows_read(vector_engine, upload)

    fill(api, 0, 10)
    small = measured()
    fill(api, 10, 90)
    files_of_the_owner(api, 200)
    large = measured()

    assert large == small
    search_rows, upload_rows = small
    # One row to know that the store holds raw points and one for each hit that is checked,
    # and the published file's association and the end of its range.
    assert search_rows["pd_raw_bytes"] == 1 + 5, search_rows
    assert search_rows["vector_store_files"] <= 2, search_rows
    # The ledger's last entries and no sum over what the store holds.
    assert upload_rows["pd_native_events"] <= 3, upload_rows
    assert upload_rows["pd_raw_bytes"] <= 1, upload_rows
    assert upload_rows["files"] <= 1, upload_rows


@pytest.mark.invariant("INV-KNW-22")
def test_an_upload_reads_the_end_of_the_ledger_while_its_statistics_are_stale(
    api, vector_engine
):
    """MySQL takes a table for small for as long as its statistics say so, and then scans it.
    A locking scan of the ledger would read, and lock, the entries of every payer and store.
    """

    def statistics(recalculate):
        with vector_engine.begin() as db:
            db.exec_driver_sql(
                f"ALTER TABLE pd_native_events STATS_AUTO_RECALC={recalculate}"
            )
            db.exec_driver_sql("ANALYZE TABLE pd_native_events")

    def upload():
        assert api.upload(RAW).status_code == 200

    statistics(0)  # of the empty ledger, and they stay
    try:
        seed_native(api)
        fill(api, 0, 50)
        upload_rows = rows_read(vector_engine, upload)
    finally:
        statistics("DEFAULT")

    assert upload_rows["pd_native_events"] <= 3, upload_rows
