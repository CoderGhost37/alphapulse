"""add macro series

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SOURCE_TABLES = (
    "transaction",
    "corporate_action",
    "cash_flow",
    "holding_snapshot",
    "market_day",
    "market_calendar_year",
    "raw_artifact",
)
OLD_SOURCES = ("amfi", "upstox", "groww", "cas", "manual", "sip_estimate")
NEW_SOURCES = (*OLD_SOURCES, "world_bank", "imf", "mospi")


def _swap_source_check(values: Sequence[str]) -> None:
    # Autogenerate does not see a changed CHECK on an existing table, so swap each by hand.
    allowed = ", ".join(f"'{value}'" for value in values)
    for table in SOURCE_TABLES:
        name = op.f(f"ck_{table}_source")
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"source IN ({allowed})")


def upgrade() -> None:
    _swap_source_check(NEW_SOURCES)
    op.create_table(
        "macro_series",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "source",
            sa.Enum(
                *NEW_SOURCES,
                name="source",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("unit", sa.String(), nullable=False),
        sa.Column(
            "frequency",
            sa.Enum(
                "annual",
                "monthly",
                name="macrofrequency",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("geography", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_macro_series")),
        sa.UniqueConstraint("source", "code", name="uq_macro_series_source_code"),
    )
    op.create_table(
        "macro_observation",
        sa.Column("series_id", sa.Integer(), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("known_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("value", sa.Numeric(precision=32, scale=16), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "extract(day FROM period_start) = 1",
            name=op.f("ck_macro_observation_period_starts_on_first"),
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_macro_observation_raw_artifact_id_raw_artifact"),
        ),
        sa.ForeignKeyConstraint(
            ["series_id"],
            ["macro_series.id"],
            name=op.f("fk_macro_observation_series_id_macro_series"),
        ),
        sa.PrimaryKeyConstraint(
            "series_id", "period_start", "known_from", name=op.f("pk_macro_observation")
        ),
    )


def downgrade() -> None:
    op.drop_table("macro_observation")
    op.drop_table("macro_series")
    op.execute(sa.text("DELETE FROM raw_artifact WHERE source IN ('world_bank', 'imf', 'mospi')"))
    _swap_source_check(OLD_SOURCES)
