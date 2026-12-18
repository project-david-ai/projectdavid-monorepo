"""Retain the exact quarantine cutoff independently of cleanup success."""

import sqlalchemy as sa
from alembic import context, op

revision = "e2b9a7d40c15"
down_revision = "d7e4a1c92f60"
branch_labels = None
depends_on = None


def upgrade():
    if context.is_offline_mode():
        raise RuntimeError("Vector erasure cutoffs require online execution")
    op.create_table(
        "pd_vector_erasure_cutoffs",
        sa.Column("subject_hash", sa.String(64), primary_key=True),
        sa.Column("at_us", sa.BigInteger(), nullable=False),
        sa.Column("accounted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.CheckConstraint("at_us >= 0", name="ck_pdvec_time"),
        mysql_engine="InnoDB",
    )


def downgrade():
    if context.is_offline_mode():
        raise RuntimeError("Cannot verify vector erasure evidence offline")
    if (
        op.get_bind()
        .execute(sa.text("SELECT 1 FROM pd_vector_erasure_cutoffs LIMIT 1"))
        .first()
    ):
        raise RuntimeError("Refusing to discard vector erasure cutoff evidence")
    op.drop_table("pd_vector_erasure_cutoffs")
