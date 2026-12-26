"""Drop legacy server_default='2048' from assistants.max_tokens.

Revision ID: d4e7f8a9b102
Revises: c91d4f2a7e03
Create Date: 2026-12-26 11:15:00.000000

New assistants created without an explicit max_tokens should persist SQL NULL
(Auto) so generation budgets defer to each model's verified provider capacity
and wallet authorization. Existing rows are left untouched.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4e7f8a9b102"
down_revision: Union[str, None] = "c91d4f2a7e03"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        "assistants",
        "max_tokens",
        existing_type=sa.Integer(),
        nullable=True,
        server_default=None,
    )


def downgrade() -> None:
    op.alter_column(
        "assistants",
        "max_tokens",
        existing_type=sa.Integer(),
        nullable=True,
        server_default="2048",
    )
