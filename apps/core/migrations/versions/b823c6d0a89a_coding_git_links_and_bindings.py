"""coding git links and workspace repositories (spec 016 phase 2c)

Revision ID: b823c6d0a89a
Revises: a7c9e2f14b83
Create Date: 2026-12-19 11:30:00.000000

The first tables of the context ``coding``: an owner's linked account on a git host, and the
repository that a thread's workspace was cloned from (contracts/git-push.md, section 2). Neither
holds a token or any other secret.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b823c6d0a89a"
down_revision: Union[str, None] = "a7c9e2f14b83"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "coding_git_links",
        sa.Column("id", sa.String(64), nullable=False),
        sa.Column("owner_id", sa.String(64), nullable=False),
        sa.Column("host", sa.String(64), nullable=False),
        sa.Column("account_id", sa.BigInteger(), nullable=False),
        sa.Column("login", sa.String(64), nullable=False),
        sa.Column("linked_at", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("owner_id", "host", name="uq_coding_git_links_owner_host"),
        sa.CheckConstraint("account_id > 0", name="ck_coding_git_links_account"),
    )
    op.create_table(
        "coding_workspace_repositories",
        sa.Column("thread_id", sa.String(64), nullable=False),
        sa.Column("owner_id", sa.String(64), nullable=False),
        sa.Column("host", sa.String(64), nullable=False),
        sa.Column("repository_id", sa.BigInteger(), nullable=False),
        sa.Column("full_name", sa.String(255), nullable=False),
        sa.Column("branch", sa.String(255), nullable=False),
        sa.Column("base_commit", sa.String(40), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("thread_id"),
        sa.ForeignKeyConstraint(["thread_id"], ["threads.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "repository_id > 0", name="ck_coding_workspace_repositories_repository"
        ),
    )
    op.create_index(
        "idx_coding_workspace_repositories_owner",
        "coding_workspace_repositories",
        ["owner_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "idx_coding_workspace_repositories_owner",
        table_name="coding_workspace_repositories",
    )
    op.drop_table("coding_workspace_repositories")
    op.drop_table("coding_git_links")
