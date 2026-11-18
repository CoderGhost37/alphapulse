"""add theme sector exposure

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "theme_sector_exposure",
        sa.Column("theme_id", sa.Integer(), nullable=False),
        sa.Column("sector_code", sa.String(), nullable=False),
        sa.Column("exposure", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=300), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "reason <> '' AND reason = btrim(reason)",
            name=op.f("ck_theme_sector_exposure_reason_trimmed"),
        ),
        sa.CheckConstraint(
            "exposure BETWEEN -2 AND 2 AND exposure <> 0",
            name=op.f("ck_theme_sector_exposure_exposure_in_range"),
        ),
        sa.ForeignKeyConstraint(
            ["sector_code"],
            ["sector.code"],
            name=op.f("fk_theme_sector_exposure_sector_code_sector"),
        ),
        sa.ForeignKeyConstraint(
            ["theme_id"], ["theme.id"], name=op.f("fk_theme_sector_exposure_theme_id_theme")
        ),
        sa.PrimaryKeyConstraint("theme_id", "sector_code", name=op.f("pk_theme_sector_exposure")),
    )


def downgrade() -> None:
    # Before any change: revision 0015 has nowhere to keep exposures.
    held = op.get_bind().execute(sa.text("SELECT count(*) FROM theme_sector_exposure")).scalar_one()
    if held:
        raise RuntimeError(
            f"{held} theme sector exposures would be lost, which revision 0015 cannot store. "
            "Remove them first."
        )
    op.drop_table("theme_sector_exposure")
