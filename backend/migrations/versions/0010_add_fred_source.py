"""add fred source

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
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
    "macro_series",
)
OLD_SOURCES = (
    "amfi",
    "upstox",
    "groww",
    "cas",
    "manual",
    "sip_estimate",
    "world_bank",
    "imf",
    "mospi",
    "nse_indices",
)
NEW_SOURCES = (*OLD_SOURCES, "fred")


def _swap_source_check(values: Sequence[str]) -> None:
    # Autogenerate does not see a changed CHECK on an existing table, so swap each by hand.
    allowed = ", ".join(f"'{value}'" for value in values)
    for table in SOURCE_TABLES:
        name = op.f(f"ck_{table}_source")
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"source IN ({allowed})")


def upgrade() -> None:
    _swap_source_check(NEW_SOURCES)


def downgrade() -> None:
    op.execute(
        "DELETE FROM macro_observation WHERE series_id IN "
        "(SELECT id FROM macro_series WHERE source = 'fred')"
    )
    op.execute("DELETE FROM macro_series WHERE source = 'fred'")
    op.execute("DELETE FROM raw_artifact WHERE source = 'fred'")
    _swap_source_check(OLD_SOURCES)
