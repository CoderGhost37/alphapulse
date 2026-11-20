"""add auditor concern

Revision ID: 0026
Revises: 0025
Create Date: 2026-11-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "auditor_concern",
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("set_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "reason <> '' AND reason = btrim(reason)",
            name=op.f("ck_auditor_concern_reason_trimmed"),
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instrument.id"],
            name=op.f("fk_auditor_concern_instrument_id_instrument"),
        ),
        sa.PrimaryKeyConstraint("instrument_id", name=op.f("pk_auditor_concern")),
    )


def downgrade() -> None:
    held = op.get_bind().execute(sa.text("SELECT count(*) FROM auditor_concern")).scalar_one()
    if held:
        raise RuntimeError(
            f"{held} auditor concerns would be lost, which revision 0025 cannot store. "
            "Clear them on the Screen screen first."
        )
    op.drop_table("auditor_concern")
