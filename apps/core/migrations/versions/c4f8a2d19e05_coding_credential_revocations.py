"""Create durable coding_credential_revocations outbox table.

Revision ID: c4f8a2d19e05
Revises: b3e7c1a9d204
Create Date: 2026-12-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from src.api.entities_api.services.coding_revocations import (
    coding_credential_revocations_table,
)

revision: str = "c4f8a2d19e05"
down_revision: str | None = "b3e7c1a9d204"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    context = op.get_context()
    if getattr(context, "as_sql", False):
        raise RuntimeError(
            "Coding credential revocations migration requires online execution"
        )
    table = coding_credential_revocations_table(sa.MetaData())
    table.create(op.get_bind(), checkfirst=False)


def downgrade() -> None:
    table = coding_credential_revocations_table(sa.MetaData())
    table.drop(op.get_bind(), checkfirst=True)
