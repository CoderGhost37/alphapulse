"""add balance sheets, cash flows, full income lines and shareholding

Revision ID: 0025
Revises: 0024
Create Date: 2026-11-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "fundamental_snapshot"
OLD_LINES = ("revenue", "operating_profit", "net_profit")
NEW_LINES = (
    *OLD_LINES,
    "revenue_from_operations",
    "other_income",
    "total_revenue",
    "total_expenses",
    "profit_before_tax",
    "tax",
    "profit_after_tax",
    "total_asset",
    "total_liability",
    "non_current_assets",
    "current_assets",
    "total_assets",
    "current_liabilities",
    "net_current_asset",
    "non_current_liabilities",
    "equity_capital",
    "total_equity_and_liabilities",
    "operating",
    "investing",
    "financing",
    "income_before_wc_changes",
    "change_in_assets",
    "change_in_liabilities",
    "change_in_wc",
    "cash_flow_from_operations",
    "cash_flow_from_investing",
    "cash_flow_from_financing",
    "total_cash_flow",
    "cash_start_of_year",
    "cash_end_of_year",
)
OLD_KEY = ("instrument_id", "basis", "period_kind", "period_month", "line", "known_from")
NEW_KEY = ("instrument_id", "statement", *OLD_KEY[1:])


def _enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True)


def _basis() -> sa.Enum:
    return _enum("statementbasis", "consolidated", "standalone")


def _swap_line_check(old_name: str, new_name: str, lines: Sequence[str]) -> None:
    # Autogenerate does not see a changed CHECK on an existing table, so swap it by hand.
    op.drop_constraint(op.f(f"ck_{TABLE}_{old_name}"), TABLE, type_="check")
    allowed = ", ".join(f"'{line}'" for line in lines)
    op.create_check_constraint(op.f(f"ck_{TABLE}_{new_name}"), TABLE, f"line IN ({allowed})")


def _key(columns: Sequence[str]) -> None:
    op.drop_constraint(op.f(f"pk_{TABLE}"), TABLE, type_="primary")
    op.create_primary_key(op.f(f"pk_{TABLE}"), TABLE, list(columns))


def upgrade() -> None:
    op.add_column(
        TABLE,
        sa.Column(
            "statement",
            _enum("statement", "income", "balance_sheet", "cash_flow"),
            nullable=False,
            server_default="income",
        ),
    )
    op.alter_column(TABLE, "statement", server_default=None)
    op.alter_column(
        TABLE,
        "line",
        type_=sa.String(length=max(len(line) for line in NEW_LINES)),
        existing_type=sa.String(length=max(len(line) for line in OLD_LINES)),
        existing_nullable=False,
    )
    _swap_line_check("incomeline", "fundamentalline", NEW_LINES)
    _key(NEW_KEY)

    op.create_table(
        "per_share_snapshot",
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column("basis", _basis(), nullable=False),
        sa.Column("period_month", sa.Date(), nullable=False),
        sa.Column("line", _enum("pershareline", "eps_basic", "eps_diluted"), nullable=False),
        sa.Column("known_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rupees", sa.Numeric(precision=20, scale=8), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "extract(day FROM period_month) = 1",
            name=op.f("ck_per_share_snapshot_period_month_on_first"),
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instrument.id"],
            name=op.f("fk_per_share_snapshot_instrument_id_instrument"),
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_per_share_snapshot_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint(
            "instrument_id",
            "basis",
            "period_month",
            "line",
            "known_from",
            name=op.f("pk_per_share_snapshot"),
        ),
    )
    op.create_table(
        "shareholding_snapshot",
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column("quarter_month", sa.Date(), nullable=False),
        sa.Column(
            "holder",
            _enum("holder", "promoters", "fii", "other_dii", "mutual_funds", "retail_and_other"),
            nullable=False,
        ),
        sa.Column("known_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("percent", sa.Numeric(precision=7, scale=4), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "extract(day FROM quarter_month) = 1",
            name=op.f("ck_shareholding_snapshot_quarter_month_on_first"),
        ),
        sa.CheckConstraint(
            "percent BETWEEN 0 AND 100", name=op.f("ck_shareholding_snapshot_percent_in_range")
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instrument.id"],
            name=op.f("fk_shareholding_snapshot_instrument_id_instrument"),
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_shareholding_snapshot_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint(
            "instrument_id",
            "quarter_month",
            "holder",
            "known_from",
            name=op.f("pk_shareholding_snapshot"),
        ),
    )


def downgrade() -> None:
    bind = op.get_bind()
    held = {
        "fundamental snapshots of a balance sheet, a cash flow or a full income statement": (
            "SELECT count(*) FROM fundamental_snapshot WHERE statement <> 'income' "
            "OR line NOT IN ('revenue', 'operating_profit', 'net_profit')"
        ),
        "per-share snapshots": "SELECT count(*) FROM per_share_snapshot",
        "shareholding snapshots": "SELECT count(*) FROM shareholding_snapshot",
    }
    for what, query in held.items():
        count = bind.execute(sa.text(query)).scalar_one()
        if count:
            raise RuntimeError(
                f"{count} {what} would be lost, which revision 0024 cannot store. "
                "Upstox no longer sends the older periods. Remove them first."
            )
    op.drop_table("shareholding_snapshot")
    op.drop_table("per_share_snapshot")
    _key(OLD_KEY)
    _swap_line_check("fundamentalline", "incomeline", OLD_LINES)
    op.alter_column(
        TABLE,
        "line",
        type_=sa.String(length=max(len(line) for line in OLD_LINES)),
        existing_type=sa.String(length=max(len(line) for line in NEW_LINES)),
        existing_nullable=False,
    )
    op.drop_column(TABLE, "statement")
