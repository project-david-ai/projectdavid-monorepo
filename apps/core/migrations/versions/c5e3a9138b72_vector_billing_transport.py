"""Durable Core storage billing transport; no automatic enrollment."""

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects.mysql import MEDIUMTEXT

revision = "c5e3a9138b72"
down_revision = "e2b9a7d40c15"
branch_labels = None
depends_on = None


def tables(metadata):
    """Pilot enrollment and independently committed authorization journal."""
    owners = sa.Table(
        "pd_storage_billing_owners",
        metadata,
        sa.Column("payer", sa.String(64), primary_key=True),
        sa.Column("enrolled_at_us", sa.BigInteger(), nullable=False),
        sa.Column("enrollment_digest", sa.String(64), nullable=False),
        sa.Column("phase", sa.String(12), nullable=False),
        *[
            sa.Column(name, sa.BigInteger(), nullable=False)
            for name in (
                "funded_until_us",
                "ack_seq",
                "indexed_bytes",
                "cursor_us",
                "settled_through_us",
                "last_cutoff_us",
            )
        ],
        sa.Column("renewal_id", sa.String(64)),
        sa.Column("quoted_at_us", sa.BigInteger()),
        sa.Column("binding_digest", sa.String(64)),
        sa.Column("activation_us", sa.BigInteger()),
        sa.CheckConstraint(
            "phase IN ('enrolling','open','closed','renewing','activating','rejecting','terminated')",
            name="ck_pdsbo_phase",
        ),
        mysql_engine="InnoDB",
    )
    # No FK: a bounded separate connection must be able to durably record a
    # proposal while the canonical owner transaction holds its user-row lock.
    intents = sa.Table(
        "pd_storage_billing_intents",
        metadata,
        sa.Column("authorization_id", sa.String(64), primary_key=True),
        sa.Column("payer", sa.String(64), nullable=False),
        sa.Column("op_key", sa.String(64), nullable=False),
        sa.Column(
            "proposal", sa.Text().with_variant(MEDIUMTEXT(), "mysql"), nullable=False
        ),
        sa.Column("quoted_at_us", sa.BigInteger(), nullable=False),
        sa.Column("valid_until_us", sa.BigInteger(), nullable=False),
        sa.Column("binding_digest", sa.String(64)),
        sa.Column("state", sa.String(12), nullable=False),
        sa.CheckConstraint(
            "state IN ('prepared','granted','fenced','accepted','rejected','denied')",
            name="ck_pdsbi_state",
        ),
        sa.Index("ix_pdsbi_owner_state", "payer", "state"),
        mysql_engine="InnoDB",
    )
    return owners, intents


def upgrade():
    if context.is_offline_mode():
        raise RuntimeError("Vector billing journal requires online execution")
    for table in tables(sa.MetaData()):
        table.create(op.get_bind(), checkfirst=False)


def downgrade():
    if context.is_offline_mode():
        raise RuntimeError("Cannot verify vector billing evidence offline")
    for name in ("pd_storage_billing_intents", "pd_storage_billing_owners"):
        if (
            op.get_bind()
            .execute(sa.select(sa.literal(1)).select_from(sa.table(name)).limit(1))
            .first()
        ):
            raise RuntimeError("Refusing to discard vector billing evidence")
    op.drop_table("pd_storage_billing_intents")
    op.drop_table("pd_storage_billing_owners")
