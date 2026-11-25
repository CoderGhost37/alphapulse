"""add picks plan

Revision ID: 0053
Revises: 0052
Create Date: 2026-11-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0053"
down_revision: str | None = "0052"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "picks_plan",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("file_sha256", sa.String(length=64), nullable=False),
        sa.Column("previous_month", sa.Date(), nullable=True),
        sa.Column("schemes_read", sa.Integer(), nullable=False),
        sa.Column("schemes_expected", sa.Integer(), nullable=False),
        sa.Column("schemes_compared", sa.Integer(), nullable=False),
        sa.Column("rule", sa.String(length=64), nullable=False),
        sa.Column("built_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("holdings_as_of", sa.Date(), nullable=False),
        sa.Column("stock_value", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("kept_value", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("budget", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("tax_total", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("tax_unestimated", sa.Integer(), nullable=False),
        sa.Column("tax_refused", sa.String(), nullable=True),
        sa.Column("exemption_used", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("trades_through", sa.Date(), nullable=True),
        sa.Column("tax_note", sa.String(), nullable=True),
        sa.CheckConstraint(
            "file_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_picks_plan_sha256_is_lowercase_hex")
        ),
        sa.CheckConstraint(
            "budget = stock_value - kept_value",
            name=op.f("ck_picks_plan_budget_is_stock_less_kept"),
        ),
        sa.CheckConstraint(
            "extract(day from month) = 1", name=op.f("ck_picks_plan_month_is_first_day")
        ),
        sa.CheckConstraint(
            "tax_unestimated >= 0", name=op.f("ck_picks_plan_unestimated_not_negative")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_picks_plan")),
    )
    op.create_table(
        "picks_plan_line",
        sa.Column("plan_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("isin", sa.String(length=12), nullable=False),
        sa.Column("instrument_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("symbol", sa.String(), nullable=True),
        sa.Column(
            "action",
            sa.Enum(
                "sell",
                "trim",
                "buy",
                "add",
                "hold",
                "keep",
                name="planaction",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "sizing",
            sa.Enum(
                "shares",
                "below_one_share",
                name="plansizing",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=True,
        ),
        sa.Column("shares", sa.Numeric(precision=20, scale=6), nullable=True),
        sa.Column("price", sa.Numeric(precision=20, scale=8), nullable=True),
        sa.Column("price_day", sa.Date(), nullable=True),
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("target_value", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("held_quantity", sa.Numeric(precision=20, scale=6), nullable=True),
        sa.Column("expected_quantity", sa.Numeric(precision=20, scale=6), nullable=True),
        sa.Column("average_price", sa.Numeric(precision=20, scale=8), nullable=True),
        sa.Column("current_weight_pct", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("target_weight_pct", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("uncapped_weight_pct", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column(
            "hold_why",
            sa.Enum(
                "within_band",
                "under_one_share",
                name="planholdwhy",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=True,
        ),
        sa.Column("rank", sa.Integer(), nullable=True),
        sa.Column("previous_rank", sa.Integer(), nullable=True),
        sa.Column("total_weight_pct", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("schemes", sa.Integer(), nullable=True),
        sa.Column("amcs", sa.Integer(), nullable=True),
        sa.Column("share_pct", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("added", sa.Integer(), nullable=True),
        sa.Column("increased", sa.Integer(), nullable=True),
        sa.Column("reduced", sa.Integer(), nullable=True),
        sa.Column("removed", sa.Integer(), nullable=True),
        sa.Column("industry", sa.String(), nullable=True),
        sa.Column("short_gain", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("long_gain", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("tax_refused", sa.String(), nullable=True),
        sa.Column(
            "tax_refused_kind",
            sa.Enum(
                "trades",
                "lot",
                name="plantaxrefusal",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=True,
        ),
        sa.Column("long_term_on", sa.Date(), nullable=True),
        sa.Column("long_term_shares", sa.Numeric(precision=20, scale=6), nullable=True),
        sa.Column("wait_saves", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("charges", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("placed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(hold_why IS NOT NULL) = (action = 'hold')",
            name=op.f("ck_picks_plan_line_hold_why_only_for_hold"),
        ),
        sa.CheckConstraint(
            "(sizing IS NOT NULL) = (action = 'buy')",
            name=op.f("ck_picks_plan_line_sizing_only_for_buy"),
        ),
        sa.CheckConstraint(
            "placed_at IS NULL OR (action IN ('sell', 'trim', 'add') OR sizing = 'shares')",
            name=op.f("ck_picks_plan_line_placed_only_for_a_sized_step"),
        ),
        sa.CheckConstraint("position >= 0", name=op.f("ck_picks_plan_line_position_not_negative")),
        sa.CheckConstraint(
            "rank IS NOT NULL OR action = 'sell'",
            name=op.f("ck_picks_plan_line_standing_unless_sell"),
        ),
        sa.CheckConstraint(
            "(tax_refused IS NULL) = (tax_refused_kind IS NULL)",
            name=op.f("ck_picks_plan_line_refusal_with_its_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instrument.id"],
            name=op.f("fk_picks_plan_line_instrument_id_instrument"),
        ),
        sa.ForeignKeyConstraint(
            ["plan_id"],
            ["picks_plan.id"],
            name=op.f("fk_picks_plan_line_plan_id_picks_plan"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("plan_id", "position", name=op.f("pk_picks_plan_line")),
        sa.UniqueConstraint("plan_id", "isin", name=op.f("uq_picks_plan_line_plan_id")),
    )


def downgrade() -> None:
    op.drop_table("picks_plan_line")
    op.drop_table("picks_plan")
