"""add sector stage

Revision ID: 0023
Revises: 0022
Create Date: 2026-11-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STAGES = ("not_started", "starting", "just_started", "underway", "fading")
CHECKS = {
    "sectorstage": f"stage IN ({', '.join(repr(stage) for stage in STAGES)})",
    "stage_or_why_not": "(stage IS NULL) = (stage_detail IS NOT NULL)",
    "week_when_staged": "stage IS NULL OR stage_week IS NOT NULL",
    "rs_when_staged": "num_nulls(rs_trend, rs_trend_before, rs_momentum, weeks_above) "
    "= CASE WHEN stage IS NULL THEN 4 ELSE 0 END",
    "momentum_is_change": "rs_momentum = rs_trend - rs_trend_before",
    "weeks_above_in_range": "weeks_above BETWEEN 0 AND 52",
    "early_only_when_starting": "NOT early OR stage IN ('starting', 'just_started')",
}


def upgrade() -> None:
    op.add_column("sector_score", sa.Column("stage", sa.String(12), nullable=True))
    op.add_column("sector_score", sa.Column("stage_detail", sa.String(), nullable=True))
    op.add_column("sector_score", sa.Column("stage_week", sa.Date(), nullable=True))
    for name in ("rs_trend", "rs_trend_before", "rs_momentum"):
        op.add_column("sector_score", sa.Column(name, sa.Numeric(10, 4), nullable=True))
    op.add_column("sector_score", sa.Column("weeks_above", sa.Integer(), nullable=True))
    op.add_column(
        "sector_score",
        sa.Column("early", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.execute(
        "UPDATE sector_score SET stage_detail = 'This run was taken before stages were built.'"
    )
    for name, condition in CHECKS.items():
        op.create_check_constraint(op.f(f"ck_sector_score_{name}"), "sector_score", condition)


def downgrade() -> None:
    for name in (
        "early",
        "weeks_above",
        "rs_momentum",
        "rs_trend_before",
        "rs_trend",
        "stage_week",
        "stage_detail",
        "stage",
    ):
        op.drop_column("sector_score", name)
