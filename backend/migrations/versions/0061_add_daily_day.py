"""add daily day

Revision ID: 0061
Revises: 0060
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0061"
down_revision: str | None = "0060"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "daily_day",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("prices_session", sa.Date(), nullable=False),
        sa.Column("built_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("groww_synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("freed_cash", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("body", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint("freed_cash >= 0", name=op.f("ck_daily_day_freed_cash_not_negative")),
        sa.CheckConstraint(
            "prices_session < trade_date", name=op.f("ck_daily_day_prices_before_trade_date")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_daily_day")),
        sa.UniqueConstraint("trade_date", name=op.f("uq_daily_day_trade_date")),
    )


def downgrade() -> None:
    op.drop_table("daily_day")
