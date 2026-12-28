"""Record what the billing service confirmed for each tool invocation.

A settlement or a release that failed, and a row that a dead process left pending, are
finished later from the row (daemons/reconcile_tool_invocations.py).

Revision ID: 7c49b44fd8b6
Revises: 8d41b6c0f2a9
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import BIGINT

revision = "7c49b44fd8b6"
down_revision = "8d41b6c0f2a9"
branch_labels = None
depends_on = None

_TABLE = "tool_invocation_attempts"


def upgrade() -> None:
    big_int = sa.BigInteger().with_variant(BIGINT(), "mysql")
    op.add_column(_TABLE, sa.Column("confirmed_at_us", big_int, nullable=True))
    op.add_column(_TABLE, sa.Column("asked_at_us", big_int, nullable=True))
    op.add_column(
        _TABLE,
        sa.Column("confirm_asks", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("ix_tia_unconfirmed", _TABLE, ["confirmed_at_us", "attempt_id"])
    op.create_index("ix_tia_status", _TABLE, ["terminal_status", "attempt_id"])


def downgrade() -> None:
    op.drop_index("ix_tia_status", table_name=_TABLE)
    op.drop_index("ix_tia_unconfirmed", table_name=_TABLE)
    op.drop_column(_TABLE, "confirm_asks")
    op.drop_column(_TABLE, "asked_at_us")
    op.drop_column(_TABLE, "confirmed_at_us")
