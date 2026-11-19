"""add index bar

Revision ID: 0021
Revises: 0020
Create Date: 2026-11-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "index_bar",
        sa.Column("index_code", sa.String(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("open", sa.Numeric(precision=20, scale=8), nullable=False),
        sa.Column("high", sa.Numeric(precision=20, scale=8), nullable=False),
        sa.Column("low", sa.Numeric(precision=20, scale=8), nullable=False),
        sa.Column("close", sa.Numeric(precision=20, scale=8), nullable=False),
        sa.Column("volume", sa.BigInteger(), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "low <= least(open, close) AND high >= greatest(open, close)",
            name=op.f("ck_index_bar_ohlc"),
        ),
        sa.CheckConstraint("low > 0", name=op.f("ck_index_bar_low_positive")),
        sa.CheckConstraint("volume >= 0", name=op.f("ck_index_bar_volume_not_negative")),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_index_bar_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint("index_code", "day", name=op.f("pk_index_bar")),
    )


def downgrade() -> None:
    op.drop_table("index_bar")
