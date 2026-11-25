"""add fund scheme changes

Revision ID: 0052
Revises: 0051
Create Date: 2026-11-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0052"
down_revision: str | None = "0051"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "fund_change_month",
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("previous_month", sa.Date(), nullable=False),
        sa.Column("schemes_expected", sa.Integer(), nullable=False),
        sa.Column("schemes_compared", sa.Integer(), nullable=False),
        sa.Column("amcs_not_compared", postgresql.ARRAY(sa.String()), nullable=False),
        sa.Column("file_sha256", sa.String(length=64), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("job_run_id", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "file_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_fund_change_month_sha256_is_lowercase_hex"),
        ),
        sa.CheckConstraint(
            "extract(day from month) = 1", name=op.f("ck_fund_change_month_month_is_first_day")
        ),
        sa.CheckConstraint(
            "previous_month < month", name=op.f("ck_fund_change_month_previous_is_earlier")
        ),
        sa.CheckConstraint(
            "schemes_expected > 0 AND schemes_compared > 0",
            name=op.f("ck_fund_change_month_counts_sane"),
        ),
        sa.ForeignKeyConstraint(
            ["job_run_id"], ["job_run.id"], name=op.f("fk_fund_change_month_job_run_id_job_run")
        ),
        sa.PrimaryKeyConstraint("month", name=op.f("pk_fund_change_month")),
    )
    op.create_table(
        "fund_change_stock",
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("isin", sa.String(length=12), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("industry", sa.String(), nullable=False),
        sa.Column("foreign", sa.Boolean(), nullable=False),
        sa.CheckConstraint(
            "isin ~ '^[A-Z]{2}[A-Z0-9]{9}[0-9]$'", name=op.f("ck_fund_change_stock_isin_format")
        ),
        sa.ForeignKeyConstraint(
            ["month"],
            ["fund_change_month.month"],
            name=op.f("fk_fund_change_stock_month_fund_change_month"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("month", "isin", name=op.f("pk_fund_change_stock")),
    )
    op.create_table(
        "fund_scheme_change",
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("isin", sa.String(length=12), nullable=False),
        sa.Column("category", sa.String(), nullable=False),
        sa.Column("scheme", sa.String(), nullable=False),
        sa.Column("amc", sa.String(), nullable=False),
        sa.Column("diversified", sa.Boolean(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "added",
                "increased",
                "reduced",
                "removed",
                "held",
                name="schemechangestatus",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("previous_weight_pct", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("weight_pct", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("shares_change_pct", sa.Numeric(precision=16, scale=4), nullable=True),
        sa.CheckConstraint(
            "(previous_weight_pct IS NULL) = (status = 'added')",
            name=op.f("ck_fund_scheme_change_previous_weight_unless_added"),
        ),
        sa.CheckConstraint(
            "(weight_pct IS NULL) = (status = 'removed')",
            name=op.f("ck_fund_scheme_change_weight_unless_removed"),
        ),
        sa.CheckConstraint(
            "shares_change_pct IS NULL OR status NOT IN ('added', 'removed')",
            name=op.f("ck_fund_scheme_change_share_change_only_when_held_both_months"),
        ),
        sa.CheckConstraint(
            "previous_weight_pct >= 0 AND weight_pct >= 0",
            name=op.f("ck_fund_scheme_change_weights_not_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["month", "isin"],
            ["fund_change_stock.month", "fund_change_stock.isin"],
            name=op.f("fk_fund_scheme_change_month_fund_change_stock"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["month"],
            ["fund_change_month.month"],
            name=op.f("fk_fund_scheme_change_month_fund_change_month"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "month", "isin", "category", "scheme", name=op.f("pk_fund_scheme_change")
        ),
    )


def downgrade() -> None:
    op.drop_table("fund_scheme_change")
    op.drop_table("fund_change_stock")
    op.drop_table("fund_change_month")
