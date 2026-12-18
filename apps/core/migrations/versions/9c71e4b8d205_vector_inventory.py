"""Add shadow native vector inventory and publication events."""

import sqlalchemy as sa
from alembic import context, op


def tables(metadata):
    inventory = sa.Table(
        "pd_native_bytes",
        metadata,
        sa.Column("assoc", sa.String(64), primary_key=True),
        sa.Column("payer", sa.String(64), nullable=False),
        sa.Column("store_id", sa.String(64), nullable=False),
        sa.Column("source_id", sa.String(64), nullable=False),
        sa.Column("generation", sa.String(64), nullable=False),
        sa.Column("nbytes", sa.BigInteger(), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.UniqueConstraint("store_id", "source_id", name="uq_pdn_store_source"),
        sa.CheckConstraint("nbytes > 0", name="ck_pdn_positive"),
        sa.Index("ix_pdn_payer", "payer"),
        mysql_engine="InnoDB",
    )
    events = sa.Table(
        "pd_native_events",
        metadata,
        sa.Column("op_key", sa.String(64), primary_key=True),
        *[
            sa.Column(name, sa.String(64), nullable=False)
            for name in (
                "payer",
                "store_id",
                "assoc",
                "source_id",
                "generation",
                "digest",
            )
        ],
        sa.Column("action_name", sa.String(12), nullable=False),
        *[
            sa.Column(name, sa.BigInteger(), nullable=False)
            for name in ("owner_seq", "store_seq", "from_bytes", "to_bytes", "at_us")
        ],
        sa.UniqueConstraint("payer", "owner_seq", name="uq_pde_owner_seq"),
        sa.UniqueConstraint("store_id", "store_seq", name="uq_pde_store_seq"),
        sa.CheckConstraint("from_bytes >= 0 AND to_bytes >= 0", name="ck_pde_bytes"),
        sa.CheckConstraint(
            "owner_seq > 0 AND store_seq > 0 AND at_us >= 0", name="ck_pde_order"
        ),
        sa.CheckConstraint(
            "action_name IN ('publish', 'detach')", name="ck_pde_action"
        ),
        mysql_engine="InnoDB",
    )
    raw = sa.Table(
        "pd_raw_bytes",
        metadata,
        sa.Column("point_id", sa.String(64), primary_key=True),
        sa.Column("payer", sa.String(64), nullable=False),
        sa.Column("store_id", sa.String(64), nullable=False),
        sa.Column("collection_name", sa.String(255), nullable=False),
        sa.Column("batch_id", sa.String(64), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=True),
        sa.Column("nbytes", sa.BigInteger(), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.CheckConstraint("nbytes > 0", name="ck_pdr_positive"),
        sa.Index("ix_pdr_owner_store", "payer", "store_id"),
        sa.Index("ix_pdr_batch", "batch_id"),
        mysql_engine="InnoDB",
    )
    return inventory, events, raw


revision = "9c71e4b8d205"
down_revision = "f2b7c91e4a63"
branch_labels = None
depends_on = None


def upgrade():
    if context.is_offline_mode():
        raise RuntimeError("Vector inventory migration requires online execution")
    for table in tables(sa.MetaData()):
        table.create(op.get_bind(), checkfirst=False)


def downgrade():
    if context.is_offline_mode():
        raise RuntimeError("Cannot verify empty vector evidence offline")
    for name in ("pd_native_events", "pd_native_bytes", "pd_raw_bytes"):
        if (
            op.get_bind()
            .execute(sa.select(sa.literal(1)).select_from(sa.table(name)).limit(1))
            .first()
        ):
            raise RuntimeError("Refusing to discard vector evidence")
    op.drop_table("pd_raw_bytes")
    op.drop_table("pd_native_events")
    op.drop_table("pd_native_bytes")
