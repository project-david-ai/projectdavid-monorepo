"""Durable logical vector inventory and immutable publication evidence."""

import sqlalchemy as sa
from sqlalchemy.dialects.mysql import MEDIUMTEXT


def raw_receipts(metadata):
    """One durable receipt per keyed batch, independent of active points."""
    return sa.Table(
        "pd_raw_receipts",
        metadata,
        sa.Column("batch_id", sa.String(64), primary_key=True),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.Column("file_processed_at", sa.BigInteger(), nullable=True),
        mysql_engine="InnoDB",
    )


def erasure_cutoffs(metadata):
    """Durable logical close boundary even if event reconciliation is pending."""
    return sa.Table(
        "pd_vector_erasure_cutoffs",
        metadata,
        sa.Column("subject_hash", sa.String(64), primary_key=True),
        sa.Column("at_us", sa.BigInteger(), nullable=False),
        sa.Column("accounted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.CheckConstraint("at_us >= 0", name="ck_pdvec_time"),
        mysql_engine="InnoDB",
    )


def lifecycle_pauses(metadata):
    return sa.Table(
        "pd_inventory_pauses",
        metadata,
        sa.Column("unit_kind", sa.String(8), primary_key=True),
        sa.Column("unit_id", sa.String(64), primary_key=True),
        sa.Column("payer", sa.String(64), nullable=False),
        sa.Column("store_id", sa.String(64), nullable=False),
        sa.Column("generation", sa.String(64), nullable=False),
        sa.Column("at_us", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("unit_kind IN ('native', 'raw')", name="ck_pdip_kind"),
        sa.CheckConstraint("at_us >= 0", name="ck_pdip_time"),
        sa.Index("ix_pdip_owner_store", "payer", "store_id"),
        mysql_engine="InnoDB",
    )


def tables(metadata, *, lifecycle=True):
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
            (
                "action_name IN ('publish', 'detach', 'suspend', 'resume')"
                if lifecycle
                else "action_name IN ('publish', 'detach')"
            ),
            name="ck_pde_action",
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


def billing_transport_tables(metadata):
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
