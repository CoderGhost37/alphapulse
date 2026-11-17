"""add quarterly frequency and year start month

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_FREQUENCIES = ("annual", "monthly")
NEW_FREQUENCIES = (*OLD_FREQUENCIES, "quarterly")


def _swap_frequency_check(values: Sequence[str]) -> None:
    # Autogenerate does not see a changed CHECK on an existing table, so swap it by hand.
    name = op.f("ck_macro_series_macrofrequency")
    op.drop_constraint(name, "macro_series", type_="check")
    allowed = ", ".join(f"'{value}'" for value in values)
    op.create_check_constraint(name, "macro_series", f"frequency IN ({allowed})")


def _frequency_length(values: Sequence[str]) -> sa.String:
    return sa.String(length=max(len(value) for value in values))


def upgrade() -> None:
    op.alter_column(
        "macro_series",
        "frequency",
        type_=_frequency_length(NEW_FREQUENCIES),
        existing_type=_frequency_length(OLD_FREQUENCIES),
        existing_nullable=False,
    )
    _swap_frequency_check(NEW_FREQUENCIES)
    op.add_column(
        "macro_series",
        sa.Column("year_start_month", sa.SmallInteger(), server_default="1", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_macro_series_year_start_month_is_a_month"),
        "macro_series",
        "year_start_month BETWEEN 1 AND 12",
    )


def downgrade() -> None:
    # Before any change: the older schema can hold neither, and dropping them would lose data.
    held = op.get_bind().scalar(
        sa.text(
            "SELECT count(*) FROM macro_series "
            "WHERE frequency = 'quarterly' OR year_start_month <> 1"
        )
    )
    if held:
        raise RuntimeError(
            f"{held} macro series are quarterly or have a year that starts after January, "
            "which revision 0010 cannot store. Remove them and their observations first."
        )
    op.drop_column("macro_series", "year_start_month")
    _swap_frequency_check(OLD_FREQUENCIES)
    op.alter_column(
        "macro_series",
        "frequency",
        type_=_frequency_length(OLD_FREQUENCIES),
        existing_type=_frequency_length(NEW_FREQUENCIES),
        existing_nullable=False,
    )
