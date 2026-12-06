"""add fund goals

Revision ID: 0058
Revises: 0057
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0058"
down_revision: str | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "fund_goal",
        sa.Column(
            "bucket",
            sa.Enum(
                "emergency",
                "short",
                "medium",
                "long",
                name="fundbucket",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("horizon_years", sa.Numeric(precision=4, scale=1), nullable=True),
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("equity_share_pct", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount > 0", name=op.f("ck_fund_goal_amount_positive")),
        sa.CheckConstraint(
            "equity_share_pct >= 0 AND equity_share_pct <= 100",
            name=op.f("ck_fund_goal_equity_share_in_range"),
        ),
        sa.CheckConstraint(
            "horizon_years > 0 AND horizon_years <= 60", name=op.f("ck_fund_goal_horizon_in_range")
        ),
        sa.PrimaryKeyConstraint("bucket", name=op.f("pk_fund_goal")),
    )
    op.create_table(
        "fund_bucket_choice",
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("scheme_id", sa.Integer(), nullable=False),
        sa.Column(
            "bucket",
            sa.Enum(
                "emergency",
                "short",
                "medium",
                "long",
                name="fundbucket",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["account.id"],
            name=op.f("fk_fund_bucket_choice_account_id_account"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["scheme_id"],
            ["scheme.id"],
            name=op.f("fk_fund_bucket_choice_scheme_id_scheme"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("account_id", "scheme_id", name=op.f("pk_fund_bucket_choice")),
    )


def downgrade() -> None:
    op.drop_table("fund_bucket_choice")
    op.drop_table("fund_goal")
