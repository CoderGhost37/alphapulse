"""count plan cash

Revision ID: 0054
Revises: 0053
Create Date: 2026-11-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0054"
down_revision: str | None = "0053"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "picks_plan",
        sa.Column("cash", sa.Numeric(precision=18, scale=4), server_default="0", nullable=False),
    )
    op.add_column(
        "picks_plan",
        sa.Column("cash_stated", sa.Boolean(), server_default="false", nullable=False),
    )
    op.create_check_constraint(op.f("ck_picks_plan_cash_not_negative"), "picks_plan", "cash >= 0")
    op.drop_constraint(op.f("ck_picks_plan_budget_is_stock_less_kept"), "picks_plan", "check")
    op.create_check_constraint(
        op.f("ck_picks_plan_budget_is_stock_less_kept_plus_cash"),
        "picks_plan",
        "budget = stock_value - kept_value + cash",
    )


def downgrade() -> None:
    # A plan built with cash has a budget the old CHECK refuses.
    if op.get_bind().execute(sa.text("SELECT 1 FROM picks_plan WHERE cash <> 0 LIMIT 1")).first():
        raise RuntimeError("Cannot downgrade while a plan built with cash is stored.")
    op.drop_constraint(
        op.f("ck_picks_plan_budget_is_stock_less_kept_plus_cash"), "picks_plan", "check"
    )
    op.create_check_constraint(
        op.f("ck_picks_plan_budget_is_stock_less_kept"),
        "picks_plan",
        "budget = stock_value - kept_value",
    )
    op.drop_constraint(op.f("ck_picks_plan_cash_not_negative"), "picks_plan", "check")
    op.drop_column("picks_plan", "cash_stated")
    op.drop_column("picks_plan", "cash")
