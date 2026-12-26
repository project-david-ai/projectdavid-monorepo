"""Create durable tool_invocation_attempts ledger for platform-tool billing.

Revision ID: a7c9e2f14b83
Revises: c5e3a9138b72
"""

import sqlalchemy as sa
from alembic import context, op

from src.api.entities_api.services.tool_invocation_service import (
    tool_invocation_attempts_table,
)

revision = "a7c9e2f14b83"
down_revision = "c5e3a9138b72"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if context.is_offline_mode():
        raise RuntimeError(
            "Tool invocation attempts migration requires online execution"
        )
    # The table as this revision made it: 7c49b44fd8b6 adds what was recorded later.
    table = tool_invocation_attempts_table(sa.MetaData(), confirmation=False)
    table.create(op.get_bind(), checkfirst=False)


def downgrade() -> None:
    if context.is_offline_mode():
        raise RuntimeError("Cannot verify tool invocation billing evidence offline")
    if (
        op.get_bind()
        .execute(
            sa.select(sa.literal(1))
            .select_from(sa.table("tool_invocation_attempts"))
            .limit(1)
        )
        .first()
    ):
        raise RuntimeError("Refusing to discard tool invocation billing evidence")
    op.drop_table("tool_invocation_attempts")
