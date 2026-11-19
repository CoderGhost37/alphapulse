"""add fundamental snapshot

Revision ID: 0022
Revises: 0021
Create Date: 2026-11-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "fundamental_snapshot",
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column(
            "basis",
            sa.Enum(
                "consolidated",
                "standalone",
                name="statementbasis",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "period_kind",
            sa.Enum(
                "quarterly", "yearly", name="periodkind", native_enum=False, create_constraint=True
            ),
            nullable=False,
        ),
        sa.Column("period_month", sa.Date(), nullable=False),
        sa.Column(
            "line",
            sa.Enum(
                "revenue",
                "operating_profit",
                "net_profit",
                name="incomeline",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("known_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("value", sa.Numeric(precision=38, scale=24), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "extract(day FROM period_month) = 1",
            name=op.f("ck_fundamental_snapshot_period_month_on_first"),
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instrument.id"],
            name=op.f("fk_fundamental_snapshot_instrument_id_instrument"),
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_fundamental_snapshot_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint(
            "instrument_id",
            "basis",
            "period_kind",
            "period_month",
            "line",
            "known_from",
            name=op.f("pk_fundamental_snapshot"),
        ),
    )


def downgrade() -> None:
    held = op.get_bind().execute(sa.text("SELECT count(*) FROM fundamental_snapshot")).scalar_one()
    if held:
        raise RuntimeError(
            f"{held} fundamental snapshots would be lost, which revision 0021 cannot store. "
            "Upstox no longer sends the older periods. Remove them first."
        )
    op.drop_table("fundamental_snapshot")
