"""Add nullable reasoning_effort columns to assistants and runs.

Revision ID: c91d4f2a7e03
Revises: b823c6d0a89a
Create Date: 2026-12-25 14:45:00.000000

Purely additive nullable VARCHAR(16) primitives matching Run.truncation_strategy
and Assistant.max_tokens conventions. NULL means "not supplied / inherit model
default". Model-specific support validation is enforced server-side.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c91d4f2a7e03"
down_revision: Union[str, None] = "b823c6d0a89a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "assistants",
        sa.Column(
            "reasoning_effort",
            sa.String(length=16),
            nullable=True,
            comment="Default reasoning effort for supported models. NULL inherits the model default.",
        ),
    )
    op.add_column(
        "runs",
        sa.Column(
            "reasoning_effort",
            sa.String(length=16),
            nullable=True,
            comment="Requested or snapshotted reasoning effort for supported models.",
        ),
    )


def downgrade() -> None:
    op.drop_column("runs", "reasoning_effort")
    op.drop_column("assistants", "reasoning_effort")
