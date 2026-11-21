"""add exit load schedule and cash flow tds

Revision ID: 0040
Revises: 0039
Create Date: 2026-11-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0040"
down_revision: str | None = "0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "exit_load_schedule",
        sa.Column("scheme_id", sa.Integer(), nullable=False),
        sa.Column(
            "unit",
            sa.Enum(
                "days", "months", name="exitloadunit", native_enum=False, create_constraint=True
            ),
            nullable=False,
        ),
        sa.Column("document_url", sa.String(), nullable=False),
        sa.Column("checked_on", sa.Date(), nullable=False),
        sa.Column("note", sa.String(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "document_url ~ '^https?://'", name=op.f("ck_exit_load_schedule_document_url_is_web")
        ),
        sa.CheckConstraint(
            "char_length(document_url) <= 1000",
            name=op.f("ck_exit_load_schedule_document_url_length"),
        ),
        sa.CheckConstraint(
            "char_length(note) <= 500", name=op.f("ck_exit_load_schedule_note_length")
        ),
        sa.ForeignKeyConstraint(
            ["scheme_id"],
            ["scheme.id"],
            name=op.f("fk_exit_load_schedule_scheme_id_scheme"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("scheme_id", name=op.f("pk_exit_load_schedule")),
    )
    op.create_table(
        "exit_load_tier",
        sa.Column("scheme_id", sa.Integer(), nullable=False),
        sa.Column("within", sa.Integer(), nullable=False),
        sa.Column("load_percent", sa.Numeric(precision=7, scale=4), nullable=False),
        sa.CheckConstraint(
            "load_percent >= 0 AND load_percent < 100", name=op.f("ck_exit_load_tier_load_in_range")
        ),
        sa.CheckConstraint("within > 0", name=op.f("ck_exit_load_tier_within_positive")),
        sa.ForeignKeyConstraint(
            ["scheme_id"],
            ["exit_load_schedule.scheme_id"],
            name=op.f("fk_exit_load_tier_scheme_id_exit_load_schedule"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("scheme_id", "within", name=op.f("pk_exit_load_tier")),
    )
    op.add_column(
        "cash_flow",
        sa.Column("tds", sa.Numeric(precision=18, scale=4), server_default="0", nullable=False),
    )
    # Autogenerate misses a CHECK added to an existing table.
    op.create_check_constraint(
        op.f("ck_cash_flow_tds_within_amount"), "cash_flow", "tds >= 0 AND tds <= amount"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_cash_flow_tds_within_amount"), "cash_flow", type_="check")
    op.drop_column("cash_flow", "tds")
    op.drop_table("exit_load_tier")
    op.drop_table("exit_load_schedule")
