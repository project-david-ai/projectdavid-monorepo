"""Create the sandbox_billing_sessions table: billed coding session time (spec 016).

Revision ID: f7b2c4d9e1a3
Revises: e5b9d3a7c1f2
Create Date: 2026-12-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from src.api.entities_api.services.sandbox_billing_service import (
    sandbox_billing_sessions_table,
)

revision: str = "f7b2c4d9e1a3"
down_revision: str | None = "e5b9d3a7c1f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    context = op.get_context()
    if getattr(context, "as_sql", False):
        raise RuntimeError("Sandbox billing migration requires online execution")
    sandbox_billing_sessions_table(sa.MetaData()).create(
        op.get_bind(), checkfirst=False
    )


def downgrade() -> None:
    context = op.get_context()
    if getattr(context, "as_sql", False):
        raise RuntimeError("Cannot verify sandbox billing evidence offline")
    if (
        op.get_bind()
        .execute(
            sa.select(sa.literal(1))
            .select_from(sa.table("sandbox_billing_sessions"))
            .limit(1)
        )
        .first()
    ):
        raise RuntimeError("Refusing to discard sandbox billing evidence")
    op.drop_table("sandbox_billing_sessions")
