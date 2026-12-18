"""Remember successful keyed raw uploads across acknowledgement loss."""

import sqlalchemy as sa
from alembic import context, op

revision = "b6f3ac421d90"
down_revision = "9c71e4b8d205"
branch_labels = None
depends_on = None


def upgrade():
    if context.is_offline_mode():
        raise RuntimeError("Raw publication receipts require online execution")
    op.create_table(
        "pd_raw_receipts",
        sa.Column("batch_id", sa.String(64), primary_key=True),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.Column("file_processed_at", sa.BigInteger(), nullable=True),
        mysql_engine="InnoDB",
    )


def downgrade():
    if context.is_offline_mode():
        raise RuntimeError("Cannot verify empty raw receipts offline")
    receipts = sa.table("pd_raw_receipts")
    if (
        op.get_bind()
        .execute(sa.select(sa.literal(1)).select_from(receipts).limit(1))
        .first()
    ):
        raise RuntimeError("Refusing to discard raw publication receipts")
    op.drop_table("pd_raw_receipts")
