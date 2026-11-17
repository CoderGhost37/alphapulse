"""add reference and price tables

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "account",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "demat", "folio", name="accountkind", native_enum=False, create_constraint=True
            ),
            nullable=False,
        ),
        sa.Column("institution", sa.String(), nullable=False),
        sa.Column("number", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_account")),
        sa.UniqueConstraint(
            "kind", "institution", "number", name="uq_account_kind_institution_number"
        ),
    )
    op.create_table(
        "instrument",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("isin", sa.String(), nullable=False),
        sa.Column("symbol", sa.String(), nullable=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column(
            "asset_class",
            sa.Enum(
                "equity",
                "gold",
                "silver",
                name="assetclass",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.CheckConstraint("isin ~ '^IN[A-Z0-9]{10}$'", name=op.f("ck_instrument_isin_format")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_instrument")),
        sa.UniqueConstraint("isin", name=op.f("uq_instrument_isin")),
    )
    op.create_table(
        "scheme",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("amfi_code", sa.Integer(), nullable=False),
        sa.Column("isin_payout_or_growth", sa.String(), nullable=True),
        sa.Column("isin_reinvestment", sa.String(), nullable=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column(
            "plan",
            sa.Enum(
                "direct", "regular", name="schemeplan", native_enum=False, create_constraint=True
            ),
            nullable=True,
        ),
        sa.Column("option", sa.String(), nullable=True),
        sa.Column("amc", sa.String(), nullable=False),
        sa.Column("category", sa.String(), nullable=True),
        sa.CheckConstraint(
            "isin_payout_or_growth ~ '^IN[A-Z0-9]{10}$'",
            name=op.f("ck_scheme_isin_payout_or_growth_format"),
        ),
        sa.CheckConstraint(
            "isin_reinvestment ~ '^IN[A-Z0-9]{10}$'",
            name=op.f("ck_scheme_isin_reinvestment_format"),
        ),
        sa.CheckConstraint("amfi_code > 0", name=op.f("ck_scheme_amfi_code_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_scheme")),
        sa.UniqueConstraint("amfi_code", name=op.f("uq_scheme_amfi_code")),
    )
    op.create_table(
        "nav_snapshot",
        sa.Column("scheme_id", sa.Integer(), nullable=False),
        sa.Column("nav_date", sa.Date(), nullable=False),
        sa.Column("nav", sa.Numeric(precision=20, scale=8), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=True),
        sa.CheckConstraint("nav > 0", name=op.f("ck_nav_snapshot_nav_positive")),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_nav_snapshot_raw_artifact_id_raw_artifact"),
        ),
        sa.ForeignKeyConstraint(
            ["scheme_id"], ["scheme.id"], name=op.f("fk_nav_snapshot_scheme_id_scheme")
        ),
        sa.PrimaryKeyConstraint("scheme_id", "nav_date", name=op.f("pk_nav_snapshot")),
    )
    op.create_table(
        "price_bar",
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column(
            "timeframe",
            sa.Enum(
                "day",
                "15m",
                "5m",
                "1m",
                name="timeframe",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("open", sa.Numeric(precision=20, scale=8), nullable=False),
        sa.Column("high", sa.Numeric(precision=20, scale=8), nullable=False),
        sa.Column("low", sa.Numeric(precision=20, scale=8), nullable=False),
        sa.Column("close", sa.Numeric(precision=20, scale=8), nullable=False),
        sa.Column("volume", sa.BigInteger(), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "timeframe <> 'day' OR (starts_at AT TIME ZONE 'Asia/Kolkata')::time = '00:00'",
            name=op.f("ck_price_bar_daily_bar_at_ist_midnight"),
        ),
        sa.CheckConstraint(
            "low <= least(open, close) AND high >= greatest(open, close)",
            name=op.f("ck_price_bar_ohlc"),
        ),
        sa.CheckConstraint("low > 0", name=op.f("ck_price_bar_low_positive")),
        sa.CheckConstraint("volume >= 0", name=op.f("ck_price_bar_volume_not_negative")),
        sa.ForeignKeyConstraint(
            ["instrument_id"], ["instrument.id"], name=op.f("fk_price_bar_instrument_id_instrument")
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_price_bar_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint(
            "instrument_id", "timeframe", "starts_at", name=op.f("pk_price_bar")
        ),
    )


def downgrade() -> None:
    op.drop_table("price_bar")
    op.drop_table("nav_snapshot")
    op.drop_table("scheme")
    op.drop_table("instrument")
    op.drop_table("account")
