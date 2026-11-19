"""add upstox instrument

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "upstox_instrument",
        sa.Column("instrument_key", sa.String(), nullable=False),
        sa.Column(
            "segment",
            sa.Enum(
                "NSE_EQ",
                "NSE_INDEX",
                name="upstoxsegment",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("isin", sa.String(), nullable=True),
        sa.Column("trading_symbol", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("series", sa.String(), nullable=False),
        sa.Column("security_type", sa.String(), nullable=True),
        sa.Column("first_seen_on", sa.Date(), nullable=False),
        sa.Column("removed_on", sa.Date(), nullable=True),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "(segment = 'NSE_EQ') = (isin IS NOT NULL)",
            name=op.f("ck_upstox_instrument_isin_iff_equity"),
        ),
        sa.CheckConstraint(
            "isin ~ '^IN[A-Z0-9]{10}$'", name=op.f("ck_upstox_instrument_isin_format")
        ),
        sa.CheckConstraint(
            "segment <> 'NSE_EQ' OR instrument_key = 'NSE_EQ|' || isin",
            name=op.f("ck_upstox_instrument_equity_key_is_isin"),
        ),
        sa.CheckConstraint(
            "removed_on >= first_seen_on", name=op.f("ck_upstox_instrument_removed_after_seen")
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_upstox_instrument_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint("instrument_key", name=op.f("pk_upstox_instrument")),
        sa.UniqueConstraint("isin", name=op.f("uq_upstox_instrument_isin")),
    )


def downgrade() -> None:
    op.drop_table("upstox_instrument")
