"""give threads and assistants from before owner_id their owner, where it is certain

Revision ID: 5c2e9a1f7b34
Revises: d4e7f8a9b102
Create Date: 2026-12-26

A thread or an assistant without an owner is managed by nobody (INV-CNV-01, INV-AGT-01): no
check of ownership falls back to who may use it any more. A row from before the column, with one
participant or one user, is given that user, but only in a database where no account was ever
erased: an erasure that kept a shared thread or assistant emptied its owner too, and whoever is
left on it is not its owner. Elsewhere those rows stay ownerless, and an operator may assign an
owner after checking one. The downgrade changes nothing: which rows were filled is not recorded.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5c2e9a1f7b34"
down_revision: str | None = "d4e7f8a9b102"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LOG = logging.getLogger("alembic.runtime.migration")

# (table, link table, the link's column): a row with exactly one link takes that user.
FILLS = (
    ("threads", "thread_participants", "thread_id"),
    ("assistants", "user_assistants", "assistant_id"),
)


def _an_account_was_erased(bind) -> bool:
    """Whether an erasure ever began here, under the receipts or before them."""
    tables = set(sa.inspect(bind).get_table_names())
    counts = []
    if "account_erasures" in tables:
        counts.append("SELECT COUNT(*) FROM account_erasures")
    if "audit_logs" in tables:
        counts.append("SELECT COUNT(*) FROM audit_logs WHERE action = 'ERASE'")
    return any(bind.execute(sa.text(count)).scalar() for count in counts)


def backfill(bind) -> None:
    if _an_account_was_erased(bind):
        for table, _, _ in FILLS:
            left = bind.execute(
                sa.text(
                    f"SELECT COUNT(*) FROM {table} WHERE owner_id IS NULL"  # nosec B608
                )
            ).scalar()
            LOG.warning(
                "%s rows of %s have no owner and stay managed by nobody: an account was "
                "erased here, so nobody left on a row is taken for its owner.",
                left,
                table,
            )
        return

    for table, link, column in FILLS:
        bind.execute(
            sa.text(
                f"UPDATE {table} SET owner_id = "  # nosec B608
                f"(SELECT MIN(user_id) FROM {link} WHERE {link}.{column} = {table}.id) "
                "WHERE owner_id IS NULL AND "
                f"(SELECT COUNT(*) FROM {link} WHERE {link}.{column} = {table}.id) = 1"
            )
        )


def upgrade() -> None:
    backfill(op.get_bind())


def downgrade() -> None:
    pass
