"""Create the user_memories table: memory across sessions (spec 020).

Revision ID: e5b9d3a7c1f2
Revises: c4f8a2d19e05
Create Date: 2026-12-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from src.api.entities_api.services.agent_memory import user_memories_table

revision: str = "e5b9d3a7c1f2"
down_revision: str | None = "c4f8a2d19e05"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    context = op.get_context()
    if getattr(context, "as_sql", False):
        raise RuntimeError("User memories migration requires online execution")
    user_memories_table(sa.MetaData()).create(op.get_bind(), checkfirst=False)


def downgrade() -> None:
    user_memories_table(sa.MetaData()).drop(op.get_bind(), checkfirst=True)
