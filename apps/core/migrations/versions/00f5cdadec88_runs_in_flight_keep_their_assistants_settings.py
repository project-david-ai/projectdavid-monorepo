"""runs that have not ended take their assistant's sampling and cap

Revision ID: 00f5cdadec88
Revises: 7c49b44fd8b6
Create Date: 2026-12-27

Before this release the engine asked a model with the Assistant's ``temperature`` and ``top_p``
and applied no Run's ``max_completion_tokens``, while a Run's row recorded what the client sent,
often the SDK's placeholder. From this release the row's values are applied (INV-RUN-14), so a Run
that has not ended loses them: it goes on as it did. The downgrade changes nothing.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "00f5cdadec88"
down_revision: str | None = "7c49b44fd8b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The column holds the names of StatusEnum.
    op.execute(
        "UPDATE runs SET temperature = NULL, top_p = NULL, max_completion_tokens = NULL "
        "WHERE status NOT IN ('completed', 'failed', 'cancelled', 'expired')"
    )


def downgrade() -> None:
    pass
