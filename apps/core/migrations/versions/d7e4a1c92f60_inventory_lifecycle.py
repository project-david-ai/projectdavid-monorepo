"""Keep reversible inventory suspensions separate from permanent detaches."""

import sqlalchemy as sa
from alembic import context, op

revision = "d7e4a1c92f60"
down_revision = "b6f3ac421d90"
branch_labels = None
depends_on = None


def _change_actions(*, lifecycle):
    predicate = (
        "action_name IN ('publish', 'detach', 'suspend', 'resume')"
        if lifecycle
        else "action_name IN ('publish', 'detach')"
    )
    if op.get_bind().dialect.name == "mysql":
        # One MySQL ALTER: never leave the events table without its check.
        if lifecycle:
            op.execute(
                sa.text(
                    "ALTER TABLE pd_native_events DROP CHECK ck_pde_action, "
                    "ADD CONSTRAINT ck_pde_action CHECK "
                    "(action_name IN ('publish','detach','suspend','resume'))"
                )
            )
        else:
            op.execute(
                sa.text(
                    "ALTER TABLE pd_native_events DROP CHECK ck_pde_action, "
                    "ADD CONSTRAINT ck_pde_action CHECK (action_name IN ('publish','detach'))"
                )
            )
    else:
        with op.batch_alter_table("pd_native_events") as batch:
            batch.drop_constraint("ck_pde_action", type_="check")
            batch.create_check_constraint("ck_pde_action", predicate)


def upgrade():
    if context.is_offline_mode():
        raise RuntimeError("Inventory lifecycle requires online execution")
    # Previous revisions did not record soft-deletion or expiry boundaries.
    # Do not invent historical effective times. Upgrade only while the
    # shadow inventory is empty, with publication stopped.
    for name in ("pd_native_bytes", "pd_raw_bytes"):
        if (
            op.get_bind()
            .execute(sa.select(sa.literal(1)).select_from(sa.table(name)).limit(1))
            .first()
        ):
            raise RuntimeError("Existing inventory requires lifecycle reconciliation")
    _change_actions(lifecycle=True)
    op.create_table(
        "pd_inventory_pauses",
        sa.Column("unit_kind", sa.String(8), primary_key=True),
        sa.Column("unit_id", sa.String(64), primary_key=True),
        sa.Column("payer", sa.String(64), nullable=False),
        sa.Column("store_id", sa.String(64), nullable=False),
        sa.Column("generation", sa.String(64), nullable=False),
        sa.Column("at_us", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("unit_kind IN ('native', 'raw')", name="ck_pdip_kind"),
        sa.CheckConstraint("at_us >= 0", name="ck_pdip_time"),
        mysql_engine="InnoDB",
    )
    op.create_index("ix_pdip_owner_store", "pd_inventory_pauses", ["payer", "store_id"])


def downgrade():
    if context.is_offline_mode():
        raise RuntimeError("Cannot verify lifecycle evidence offline")
    if (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT 1 FROM pd_native_events WHERE action_name IN ('suspend','resume') LIMIT 1"
            )
        )
        .first()
        or op.get_bind()
        .execute(sa.text("SELECT 1 FROM pd_inventory_pauses LIMIT 1"))
        .first()
    ):
        raise RuntimeError("Refusing to discard lifecycle evidence")
    _change_actions(lifecycle=False)
    op.drop_table("pd_inventory_pauses")
