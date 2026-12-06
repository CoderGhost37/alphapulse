"""a rule for each trendcalm review and run

The Trend 20 engine now runs every rule in `alphapulse.trendcalm.rule.RULES`, and Midcap Trend
20 is the second. Each review and run names its rule. Every row stored so far is Trend 20's, so
the column defaults to it and no stored review or run changes. A review is now one per rule and
trade date, and a run one per rule, fingerprint and session.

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
    for table in ("trendcalm_review", "trendcalm_run"):
        op.add_column(
            table,
            sa.Column("rule", sa.String(length=32), server_default="trend20", nullable=False),
        )
    op.drop_constraint("uq_trendcalm_review_trade_date", "trendcalm_review", type_="unique")
    op.create_unique_constraint(
        "uq_trendcalm_review_rule_trade_date", "trendcalm_review", ["rule", "trade_date"]
    )
    op.drop_constraint("uq_trendcalm_run_rule_session", "trendcalm_run", type_="unique")
    op.create_unique_constraint(
        "uq_trendcalm_run_rule_session", "trendcalm_run", ["rule", "fingerprint", "last_session"]
    )


def downgrade() -> None:
    # The older schema holds one rule, so the other rules' rows go.
    op.execute("DELETE FROM trendcalm_run WHERE rule <> 'trend20'")
    op.execute("DELETE FROM trendcalm_review WHERE rule <> 'trend20'")
    op.drop_constraint("uq_trendcalm_run_rule_session", "trendcalm_run", type_="unique")
    op.create_unique_constraint(
        "uq_trendcalm_run_rule_session", "trendcalm_run", ["fingerprint", "last_session"]
    )
    op.drop_constraint("uq_trendcalm_review_rule_trade_date", "trendcalm_review", type_="unique")
    op.create_unique_constraint(
        "uq_trendcalm_review_trade_date", "trendcalm_review", ["trade_date"]
    )
    for table in ("trendcalm_run", "trendcalm_review"):
        op.drop_column(table, "rule")
