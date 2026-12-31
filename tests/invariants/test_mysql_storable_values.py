"""The limits that Core refuses a client's value by are those of the database that its migrations
build, on MySQL (marker ``mysql``): INV-ARC-13. ``test_storable_values.py`` has the refusals.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from fastapi import HTTPException

from src.api.entities_api.models.models import Action, Assistant, File, Message, Run
from src.api.entities_api.services.storable_values import refuse_unstorable

from test_mysql_run_claim import engine  # noqa: F401  (a fixture)
from test_storable_values import (  # noqa: F401  (a fixture)
    INT_MAX,
    service,
    test_what_just_fits_is_stored_as_it_was_sent as store_what_just_fits,
)

pytestmark = pytest.mark.mysql

#: What Core asks the check about, by the table and the column that it ends in.
ASKED = {
    Assistant: "id name description model instructions response_format max_tokens max_turns",
    Run: "model instructions last_error incomplete_details started_at",
    Message: "content tool_id tool_call_id",
    Action: "tool_name tool_call_id status turn_index",
    File: "purpose",
}


def _refused(model, field, value):
    try:
        refuse_unstorable(model, {field: value})
    except HTTPException as refused:
        assert refused.status_code == 422
        return True
    return False


@pytest.mark.invariant("INV-ARC-13")
def test_the_check_knows_the_limits_of_the_database(mysql_database):
    server = sa.create_engine(mysql_database.address)
    with server.connect() as connection:
        rows = connection.execute(
            sa.text(
                "SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE, CHARACTER_MAXIMUM_LENGTH "
                "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = :name"
            ),
            {"name": mysql_database.name},
        ).all()
    server.dispose()
    columns = {(table, column): (kind, length) for table, column, kind, length in rows}
    for model, fields in ASKED.items():
        for field in fields.split():
            kind, limit = columns[(model.__tablename__, field)]
            if kind == "int":
                assert not _refused(model, field, INT_MAX), field
                assert _refused(model, field, INT_MAX + 1), field
            elif kind == "longtext":  # four gigabytes, more than a request can bring
                assert not _refused(model, field, "a" * 100_000), field
            else:
                assert kind in ("varchar", "text"), (field, kind)
                assert not _refused(model, field, "a" * limit), (field, limit)
                assert _refused(model, field, "a" * (limit + 1)), (field, limit)


@pytest.mark.invariant("INV-ARC-13")
def test_the_server_stores_what_just_fits(service):  # noqa: F811
    store_what_just_fits(service)
