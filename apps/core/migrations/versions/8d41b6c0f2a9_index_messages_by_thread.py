"""index messages by thread and sequence

Revision ID: 8d41b6c0f2a9
Revises: 5c2e9a1f7b34
Create Date: 2026-12-26

Every history read, thread delete and formatted list reads one thread's messages. Without an
index on ``thread_id`` each of them read the whole table, and in MySQL a delete locked every row
that it read, so one tenant's delete could hold up every tenant's writes (INV-CNV-12). The index
is built in place while writes go on.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8d41b6c0f2a9"
down_revision: str | None = "5c2e9a1f7b34"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "messages"
INDEX = "ix_messages_thread_sequence"


def _indexed() -> bool:
    return any(
        index["name"] == INDEX for index in sa.inspect(op.get_bind()).get_indexes(TABLE)
    )


def upgrade() -> None:
    if _indexed():
        return
    if op.get_bind().dialect.name == "mysql":
        # Refused rather than copied or locked, should the server be unable to build it online.
        op.execute(
            sa.text(
                f"ALTER TABLE {TABLE} ADD INDEX {INDEX} (thread_id, sequence_no), "
                "ALGORITHM=INPLACE, LOCK=NONE"
            )
        )
    else:
        op.create_index(INDEX, TABLE, ["thread_id", "sequence_no"])


def downgrade() -> None:
    if _indexed():
        op.drop_index(INDEX, table_name=TABLE)
