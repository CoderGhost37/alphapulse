"""add instrument tracked_at

Revision ID: 0035
Revises: 0034
Create Date: 2026-11-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0035"
down_revision: str | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("instrument", sa.Column("tracked_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        op.f("ck_instrument_tracked_is_metal"),
        "instrument",
        "tracked_at IS NULL OR asset_class IN ('gold', 'silver')",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_instrument_tracked_is_metal"), "instrument", type_="check")
    op.drop_column("instrument", "tracked_at")
