"""add ledger tables

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "cash_flow",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "dividend", "charge", name="cashflowkind", native_enum=False, create_constraint=True
            ),
            nullable=False,
        ),
        sa.Column("paid_on", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column(
            "source",
            sa.Enum(
                "amfi",
                "upstox",
                "groww",
                "cas",
                "manual",
                "sip_estimate",
                name="source",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("source_ref", sa.String(), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=True),
        sa.Column("instrument_id", sa.Integer(), nullable=True),
        sa.Column("scheme_id", sa.Integer(), nullable=True),
        sa.CheckConstraint("amount > 0", name=op.f("ck_cash_flow_amount_positive")),
        sa.CheckConstraint(
            "num_nonnulls(instrument_id, scheme_id) = 1",
            name=op.f("ck_cash_flow_one_holding_target"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"], ["account.id"], name=op.f("fk_cash_flow_account_id_account")
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"], ["instrument.id"], name=op.f("fk_cash_flow_instrument_id_instrument")
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_cash_flow_raw_artifact_id_raw_artifact"),
        ),
        sa.ForeignKeyConstraint(
            ["scheme_id"], ["scheme.id"], name=op.f("fk_cash_flow_scheme_id_scheme")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cash_flow")),
        sa.UniqueConstraint("source", "source_ref", name="uq_cash_flow_source_source_ref"),
    )
    op.create_table(
        "corporate_action",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column(
            "type",
            sa.Enum(
                "split",
                "bonus",
                name="corporateactiontype",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("ex_date", sa.Date(), nullable=False),
        sa.Column("ratio_from", sa.Integer(), nullable=False),
        sa.Column("ratio_to", sa.Integer(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "source",
            sa.Enum(
                "amfi",
                "upstox",
                "groww",
                "cas",
                "manual",
                "sip_estimate",
                name="source",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "ratio_from > 0 AND ratio_to > 0", name=op.f("ck_corporate_action_ratio_positive")
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instrument.id"],
            name=op.f("fk_corporate_action_instrument_id_instrument"),
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_corporate_action_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_corporate_action")),
        sa.UniqueConstraint(
            "instrument_id", "type", "ex_date", name="uq_corporate_action_instrument_type_ex_date"
        ),
    )
    op.create_table(
        "holding_snapshot",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "source",
            sa.Enum(
                "amfi",
                "upstox",
                "groww",
                "cas",
                "manual",
                "sip_estimate",
                name="source",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("as_of", sa.Date(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("average_price", sa.Numeric(precision=20, scale=8), nullable=True),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=True),
        sa.Column("instrument_id", sa.Integer(), nullable=True),
        sa.Column("scheme_id", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "average_price >= 0", name=op.f("ck_holding_snapshot_average_price_not_negative")
        ),
        sa.CheckConstraint(
            "num_nonnulls(instrument_id, scheme_id) = 1",
            name=op.f("ck_holding_snapshot_one_holding_target"),
        ),
        sa.CheckConstraint("quantity >= 0", name=op.f("ck_holding_snapshot_quantity_not_negative")),
        sa.ForeignKeyConstraint(
            ["account_id"], ["account.id"], name=op.f("fk_holding_snapshot_account_id_account")
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instrument.id"],
            name=op.f("fk_holding_snapshot_instrument_id_instrument"),
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_holding_snapshot_raw_artifact_id_raw_artifact"),
        ),
        sa.ForeignKeyConstraint(
            ["scheme_id"], ["scheme.id"], name=op.f("fk_holding_snapshot_scheme_id_scheme")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_holding_snapshot")),
        sa.UniqueConstraint(
            "source",
            "account_id",
            "instrument_id",
            "scheme_id",
            "as_of",
            name="uq_holding_snapshot_source_account_holding_as_of",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_table(
        "transaction",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column(
            "type",
            sa.Enum(
                "buy",
                "sell",
                "switch_in",
                "switch_out",
                "dividend_reinvestment",
                name="transactiontype",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("quantity", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("price", sa.Numeric(precision=20, scale=8), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("fees", sa.Numeric(precision=18, scale=4), server_default="0", nullable=False),
        sa.Column(
            "source",
            sa.Enum(
                "amfi",
                "upstox",
                "groww",
                "cas",
                "manual",
                "sip_estimate",
                name="source",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("source_ref", sa.String(), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=True),
        sa.Column("instrument_id", sa.Integer(), nullable=True),
        sa.Column("scheme_id", sa.Integer(), nullable=True),
        sa.CheckConstraint("amount >= 0", name=op.f("ck_transaction_amount_not_negative")),
        sa.CheckConstraint("fees >= 0", name=op.f("ck_transaction_fees_not_negative")),
        sa.CheckConstraint(
            "num_nonnulls(instrument_id, scheme_id) = 1",
            name=op.f("ck_transaction_one_holding_target"),
        ),
        sa.CheckConstraint("price >= 0", name=op.f("ck_transaction_price_not_negative")),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_transaction_quantity_positive")),
        sa.ForeignKeyConstraint(
            ["account_id"], ["account.id"], name=op.f("fk_transaction_account_id_account")
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instrument.id"],
            name=op.f("fk_transaction_instrument_id_instrument"),
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_transaction_raw_artifact_id_raw_artifact"),
        ),
        sa.ForeignKeyConstraint(
            ["scheme_id"], ["scheme.id"], name=op.f("fk_transaction_scheme_id_scheme")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transaction")),
        sa.UniqueConstraint("source", "source_ref", name="uq_transaction_source_source_ref"),
    )
    op.create_table(
        "lot",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("acquired_on", sa.Date(), nullable=False),
        sa.Column("original_quantity", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("remaining_quantity", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("unit_cost", sa.Numeric(precision=20, scale=8), nullable=False),
        sa.Column("fees", sa.Numeric(precision=18, scale=4), server_default="0", nullable=False),
        sa.Column("stt_paid", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("transaction_id", sa.Integer(), nullable=True),
        sa.Column("corporate_action_id", sa.Integer(), nullable=True),
        sa.Column("parent_lot_id", sa.Integer(), nullable=True),
        sa.Column("locked_until", sa.Date(), nullable=True),
        sa.Column("fair_value_2018_01_31", sa.Numeric(precision=20, scale=8), nullable=True),
        sa.Column("instrument_id", sa.Integer(), nullable=True),
        sa.Column("scheme_id", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "(corporate_action_id IS NULL) = (parent_lot_id IS NULL)",
            name=op.f("ck_lot_corporate_action_has_parent"),
        ),
        sa.CheckConstraint("fair_value_2018_01_31 > 0", name=op.f("ck_lot_fair_value_positive")),
        sa.CheckConstraint("fees >= 0", name=op.f("ck_lot_fees_not_negative")),
        sa.CheckConstraint(
            "num_nonnulls(instrument_id, scheme_id) = 1", name=op.f("ck_lot_one_holding_target")
        ),
        sa.CheckConstraint(
            "num_nonnulls(transaction_id, corporate_action_id) = 1", name=op.f("ck_lot_one_origin")
        ),
        sa.CheckConstraint("original_quantity > 0", name=op.f("ck_lot_original_quantity_positive")),
        sa.CheckConstraint(
            "remaining_quantity >= 0 AND remaining_quantity <= original_quantity",
            name=op.f("ck_lot_remaining_within_original"),
        ),
        sa.CheckConstraint("unit_cost >= 0", name=op.f("ck_lot_unit_cost_not_negative")),
        sa.ForeignKeyConstraint(
            ["account_id"], ["account.id"], name=op.f("fk_lot_account_id_account")
        ),
        sa.ForeignKeyConstraint(
            ["corporate_action_id"],
            ["corporate_action.id"],
            name=op.f("fk_lot_corporate_action_id_corporate_action"),
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"], ["instrument.id"], name=op.f("fk_lot_instrument_id_instrument")
        ),
        sa.ForeignKeyConstraint(
            ["parent_lot_id"], ["lot.id"], name=op.f("fk_lot_parent_lot_id_lot")
        ),
        sa.ForeignKeyConstraint(["scheme_id"], ["scheme.id"], name=op.f("fk_lot_scheme_id_scheme")),
        sa.ForeignKeyConstraint(
            ["transaction_id"], ["transaction.id"], name=op.f("fk_lot_transaction_id_transaction")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_lot")),
        sa.UniqueConstraint(
            "corporate_action_id", "parent_lot_id", name="uq_lot_corporate_action_parent_lot"
        ),
        sa.UniqueConstraint("transaction_id", name="uq_lot_transaction_id"),
    )
    op.create_table(
        "lot_match",
        sa.Column("sell_transaction_id", sa.Integer(), nullable=False),
        sa.Column("lot_id", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_lot_match_quantity_positive")),
        sa.ForeignKeyConstraint(["lot_id"], ["lot.id"], name=op.f("fk_lot_match_lot_id_lot")),
        sa.ForeignKeyConstraint(
            ["sell_transaction_id"],
            ["transaction.id"],
            name=op.f("fk_lot_match_sell_transaction_id_transaction"),
        ),
        sa.PrimaryKeyConstraint("sell_transaction_id", "lot_id", name=op.f("pk_lot_match")),
    )


def downgrade() -> None:
    op.drop_table("lot_match")
    op.drop_table("lot")
    op.drop_table("transaction")
    op.drop_table("holding_snapshot")
    op.drop_table("corporate_action")
    op.drop_table("cash_flow")
