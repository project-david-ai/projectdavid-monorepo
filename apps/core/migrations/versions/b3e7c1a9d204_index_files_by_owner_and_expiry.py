"""index files by owner and expiry

Revision ID: b3e7c1a9d204
Revises: 00f5cdadec88
Create Date: 2026-12-27

Before the inventory records an upload it asks which of the owner's files have expired. Without
this index that read every file of the owner, once for each point of an upload (INV-KNW-22). The
index is built in place while writes go on.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b3e7c1a9d204"
down_revision: str | None = "00f5cdadec88"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "files"
INDEX = "ix_files_owner_expiry"


def _indexes() -> list:
    return sa.inspect(op.get_bind()).get_indexes(TABLE)


def upgrade() -> None:
    if any(index["name"] == INDEX for index in _indexes()):
        return
    if op.get_bind().dialect.name == "mysql":
        # Refused rather than copied or locked, should the server be unable to build it online.
        op.execute(
            sa.text(
                f"ALTER TABLE {TABLE} ADD INDEX {INDEX} (user_id, expires_at), "
                "ALGORITHM=INPLACE, LOCK=NONE"
            )
        )
    else:
        op.create_index(INDEX, TABLE, ["user_id", "expires_at"])


def downgrade() -> None:
    indexes = _indexes()
    if not any(index["name"] == INDEX for index in indexes):
        return
    # MySQL may have dropped the index it made for the foreign key once this one covered it,
    # and then refuses to leave the key without one.
    if not any(
        index["name"] != INDEX and index["column_names"][:1] == ["user_id"]
        for index in indexes
    ):
        op.create_index("user_id", TABLE, ["user_id"])
    op.drop_index(INDEX, table_name=TABLE)
