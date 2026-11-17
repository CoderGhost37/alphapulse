"""add market calendar

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "market_calendar_year",
        sa.Column("year", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column(
            "source",
            sa.Enum(
                "amfi",
                "upstox",
                "groww",
                "cas",
                "manual",
                "sip_estimate",
                name="source",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "year BETWEEN 2000 AND 2100", name=op.f("ck_market_calendar_year_year_in_range")
        ),
        sa.PrimaryKeyConstraint("year", name=op.f("pk_market_calendar_year")),
    )
    op.create_table(
        "market_day",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "holiday",
                "special_session",
                name="marketdaykind",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("opens_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closes_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "source",
            sa.Enum(
                "amfi",
                "upstox",
                "groww",
                "cas",
                "manual",
                "sip_estimate",
                name="source",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(kind = 'special_session') = (opens_at IS NOT NULL)",
            name=op.f("ck_market_day_special_session_has_times"),
        ),
        sa.CheckConstraint(
            "(opens_at AT TIME ZONE 'Asia/Kolkata')::date = day",
            name=op.f("ck_market_day_session_on_its_day"),
        ),
        sa.CheckConstraint(
            "(opens_at IS NULL) = (closes_at IS NULL)", name=op.f("ck_market_day_opens_with_close")
        ),
        sa.CheckConstraint("closes_at > opens_at", name=op.f("ck_market_day_closes_after_open")),
        sa.PrimaryKeyConstraint("day", name=op.f("pk_market_day")),
    )


def downgrade() -> None:
    op.drop_table("market_day")
    op.drop_table("market_calendar_year")
