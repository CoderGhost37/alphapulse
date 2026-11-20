"""add market flow

Revision ID: 0037
Revises: 0036
Create Date: 2026-11-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0037"
down_revision: str | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "market_flow",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column(
            "participant",
            sa.Enum(
                "fii", "dii", name="flowparticipant", native_enum=False, create_constraint=True
            ),
            nullable=False,
        ),
        sa.Column("segment", sa.String(), nullable=False),
        sa.Column("known_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("buy", sa.Numeric(precision=38, scale=24), nullable=False),
        sa.Column("sell", sa.Numeric(precision=38, scale=24), nullable=False),
        sa.Column("net", sa.Numeric(precision=38, scale=24), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "buy >= 0 AND sell >= 0", name=op.f("ck_market_flow_amounts_not_negative")
        ),
        sa.CheckConstraint("net = buy - sell", name=op.f("ck_market_flow_net_is_buy_less_sell")),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_market_flow_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint(
            "day", "participant", "segment", "known_from", name=op.f("pk_market_flow")
        ),
    )


def downgrade() -> None:
    op.drop_table("market_flow")
