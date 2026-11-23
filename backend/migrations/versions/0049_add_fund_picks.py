"""add fund picks

Revision ID: 0049
Revises: 0048
Create Date: 2026-11-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0049"
down_revision: str | None = "0048"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = ("rule", "data_health")
NEW_KINDS = ("rule", "data_health", "fund_picks")


def _kinds(kinds: Sequence[str]) -> None:
    """Autogenerate does not see a changed CHECK on an existing table, so it is swapped by
    hand. No new kind is longer than `data_health`, so the column keeps its size.
    """
    name = op.f("ck_suggestion_suggestionkind")
    op.drop_constraint(name, "suggestion", type_="check")
    quoted = ", ".join(f"'{value}'" for value in kinds)
    op.create_check_constraint(name, "suggestion", f"kind IN ({quoted})")


def upgrade() -> None:
    op.create_table(
        "fund_month",
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("previous_month", sa.Date(), nullable=True),
        sa.Column("schemes_read", sa.Integer(), nullable=False),
        sa.Column("schemes_expected", sa.Integer(), nullable=False),
        sa.Column("schemes_compared", sa.Integer(), nullable=False),
        sa.Column("file_sha256", sa.String(length=64), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("job_run_id", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "file_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_fund_month_sha256_is_lowercase_hex")
        ),
        sa.CheckConstraint(
            "(previous_month IS NULL) = (schemes_compared = 0)",
            name=op.f("ck_fund_month_compared_when_previous"),
        ),
        sa.CheckConstraint(
            "extract(day from month) = 1", name=op.f("ck_fund_month_month_is_first_day")
        ),
        sa.CheckConstraint(
            "previous_month IS NULL OR previous_month < month",
            name=op.f("ck_fund_month_previous_is_earlier"),
        ),
        sa.CheckConstraint(
            "schemes_read > 0 AND schemes_expected > 0 AND schemes_compared >= 0",
            name=op.f("ck_fund_month_counts_sane"),
        ),
        sa.ForeignKeyConstraint(
            ["job_run_id"], ["job_run.id"], name=op.f("fk_fund_month_job_run_id_job_run")
        ),
        sa.PrimaryKeyConstraint("month", name=op.f("pk_fund_month")),
    )
    op.create_table(
        "fund_stock",
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("isin", sa.String(length=12), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("industry", sa.String(), nullable=False),
        sa.Column("foreign", sa.Boolean(), nullable=False),
        sa.Column("total_weight_pct", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("schemes", sa.Integer(), nullable=False),
        sa.Column("amcs", sa.Integer(), nullable=False),
        sa.Column("value_crore", sa.Numeric(precision=38, scale=24), nullable=False),
        sa.Column("share_pct", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("added", sa.Integer(), nullable=False),
        sa.Column("increased", sa.Integer(), nullable=False),
        sa.Column("reduced", sa.Integer(), nullable=False),
        sa.Column("removed", sa.Integer(), nullable=False),
        sa.Column("previous_total_weight_pct", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("previous_schemes", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "isin ~ '^[A-Z]{2}[A-Z0-9]{9}[0-9]$'", name=op.f("ck_fund_stock_isin_format")
        ),
        sa.CheckConstraint(
            "(previous_total_weight_pct IS NULL) = (previous_schemes IS NULL)",
            name=op.f("ck_fund_stock_previous_together"),
        ),
        sa.CheckConstraint(
            "added + increased + reduced <= schemes",
            name=op.f("ck_fund_stock_changes_within_holders"),
        ),
        sa.CheckConstraint(
            "added >= 0 AND increased >= 0 AND reduced >= 0 AND removed >= 0",
            name=op.f("ck_fund_stock_changes_not_negative"),
        ),
        sa.CheckConstraint(
            "schemes >= 0 AND amcs >= 0 AND amcs <= schemes",
            name=op.f("ck_fund_stock_holders_sane"),
        ),
        sa.CheckConstraint("total_weight_pct >= 0", name=op.f("ck_fund_stock_weight_not_negative")),
        sa.ForeignKeyConstraint(
            ["month"],
            ["fund_month.month"],
            name=op.f("fk_fund_stock_month_fund_month"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("month", "isin", name=op.f("pk_fund_stock")),
    )
    _kinds(NEW_KINDS)
    op.drop_constraint(op.f("ck_suggestion_health_has_detail"), "suggestion", type_="check")
    op.create_check_constraint(
        op.f("ck_suggestion_detail_unless_rule"), "suggestion", "(kind = 'rule') = (detail IS NULL)"
    )


def downgrade() -> None:
    # Their notifications go with them (ON DELETE CASCADE).
    op.execute("DELETE FROM suggestion WHERE kind = 'fund_picks'")
    op.drop_constraint(op.f("ck_suggestion_detail_unless_rule"), "suggestion", type_="check")
    op.create_check_constraint(
        op.f("ck_suggestion_health_has_detail"),
        "suggestion",
        "(kind = 'data_health') = (detail IS NOT NULL)",
    )
    _kinds(OLD_KINDS)
    op.drop_table("fund_stock")
    op.drop_table("fund_month")
