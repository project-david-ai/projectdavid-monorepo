"""Add nullable cache-write input token evidence.

Revision ID: f2b7c91e4a63
Revises: e41a8c7d2b95
"""

import sqlalchemy as sa
from alembic import context, op

revision = "f2b7c91e4a63"
down_revision = "e41a8c7d2b95"
branch_labels = None
depends_on = None

_TABLE = "inference_usage_attempts"
_BASE_NULL = (
    "input_tokens IS NULL AND output_tokens IS NULL AND total_tokens IS NULL "
    "AND cached_input_tokens IS NULL AND reasoning_output_tokens IS NULL"
)
_BASE_PRESENT = (
    "input_tokens IS NOT NULL OR output_tokens IS NOT NULL OR total_tokens IS NOT NULL "
    "OR cached_input_tokens IS NOT NULL OR reasoning_output_tokens IS NOT NULL"
)


def _authority(include_write: bool) -> str:
    null = _BASE_NULL + (
        " AND cache_write_input_tokens IS NULL" if include_write else ""
    )
    present = _BASE_PRESENT + (
        " OR cache_write_input_tokens IS NOT NULL" if include_write else ""
    )
    return f"(authority = 'unavailable' AND {null}) OR (authority <> 'unavailable' AND ({present}))"


def upgrade() -> None:
    with op.batch_alter_table(_TABLE) as batch:
        batch.add_column(
            sa.Column("cache_write_input_tokens", sa.BigInteger(), nullable=True)
        )
        batch.drop_constraint("ck_iua_authority_counts", type_="check")
        batch.create_check_constraint("ck_iua_authority_counts", _authority(True))
        batch.create_check_constraint(
            "ck_iua_cache_write_input_tokens_nonnegative",
            "cache_write_input_tokens >= 0",
        )
        batch.create_check_constraint(
            "ck_iua_cache_write_subset",
            "cache_write_input_tokens IS NULL OR input_tokens IS NULL OR "
            "(cache_write_input_tokens <= input_tokens AND "
            "(cached_input_tokens IS NULL OR cached_input_tokens <= "
            "input_tokens - cache_write_input_tokens))",
        )


def downgrade() -> None:
    # Writers must be quiesced. Even a recorded zero is historical evidence.
    if context.is_offline_mode():
        raise RuntimeError("Offline downgrade cannot verify cache-write evidence")
    if (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT 1 FROM inference_usage_attempts WHERE cache_write_input_tokens IS NOT NULL LIMIT 1"
            )
        )
        .first()
        is not None
    ):
        raise RuntimeError("Refusing to discard recorded cache-write token evidence")
    with op.batch_alter_table(_TABLE) as batch:
        batch.drop_constraint("ck_iua_cache_write_subset", type_="check")
        batch.drop_constraint(
            "ck_iua_cache_write_input_tokens_nonnegative", type_="check"
        )
        batch.drop_constraint("ck_iua_authority_counts", type_="check")
        batch.create_check_constraint("ck_iua_authority_counts", _authority(False))
        batch.drop_column("cache_write_input_tokens")
