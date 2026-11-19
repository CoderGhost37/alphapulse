"""add sector activity series

Revision ID: 0018
Revises: 0017
Create Date: 2026-11-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sector_activity_series",
        sa.Column("sector_code", sa.String(), nullable=False),
        sa.Column("series_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=300), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "reason <> '' AND reason = btrim(reason)",
            name=op.f("ck_sector_activity_series_reason_trimmed"),
        ),
        sa.ForeignKeyConstraint(
            ["sector_code"],
            ["sector.code"],
            name=op.f("fk_sector_activity_series_sector_code_sector"),
        ),
        sa.ForeignKeyConstraint(
            ["series_id"],
            ["macro_series.id"],
            name=op.f("fk_sector_activity_series_series_id_macro_series"),
        ),
        sa.PrimaryKeyConstraint("sector_code", name=op.f("pk_sector_activity_series")),
    )


def downgrade() -> None:
    # Before any change: revision 0017 has nowhere to keep the choices.
    held = (
        op.get_bind().execute(sa.text("SELECT count(*) FROM sector_activity_series")).scalar_one()
    )
    if held:
        raise RuntimeError(
            f"{held} sector activity series choices would be lost, which revision 0017 cannot "
            "store. Remove them first."
        )
    op.drop_table("sector_activity_series")
