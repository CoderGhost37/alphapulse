"""add trendcalm

Revision ID: 0055
Revises: 0054
Create Date: 2026-11-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0055"
down_revision: str | None = "0054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "trendcalm_review",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("signal_date", sa.Date(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("open", sa.Boolean(), nullable=False),
        sa.Column("starting_point", sa.Boolean(), nullable=False),
        sa.Column("members", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("leavers", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("entrants", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("moved", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("universe_size", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "fingerprint ~ '^[0-9a-f]{64}$'", name=op.f("ck_trendcalm_review_fingerprint_hex")
        ),
        sa.CheckConstraint(
            "trade_date > signal_date", name=op.f("ck_trendcalm_review_trades_after_signal")
        ),
        sa.CheckConstraint(
            "universe_size >= 0", name=op.f("ck_trendcalm_review_universe_size_not_negative")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trendcalm_review")),
        sa.UniqueConstraint("trade_date", name=op.f("uq_trendcalm_review_trade_date")),
    )
    op.create_table(
        "trendcalm_run",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("taken_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("last_session", sa.Date(), nullable=False),
        sa.Column("restated", sa.Boolean(), nullable=False),
        sa.Column("record", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint(
            "fingerprint ~ '^[0-9a-f]{64}$'", name=op.f("ck_trendcalm_run_fingerprint_hex")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trendcalm_run")),
        sa.UniqueConstraint("fingerprint", "last_session", name="uq_trendcalm_run_rule_session"),
    )
    op.create_index("ix_trendcalm_run_taken_at", "trendcalm_run", ["taken_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_trendcalm_run_taken_at", table_name="trendcalm_run")
    op.drop_table("trendcalm_run")
    op.drop_table("trendcalm_review")
