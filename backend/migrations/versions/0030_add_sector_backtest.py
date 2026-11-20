"""add sector backtest

Revision ID: 0030
Revises: 0029
Create Date: 2026-11-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sector_backtest",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("taken_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("job_run_id", sa.Integer(), nullable=True),
        sa.Column("method", sa.String(length=40), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("settings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("summary", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint(
            "fingerprint ~ '^[0-9a-f]{64}$'", name=op.f("ck_sector_backtest_fingerprint_hex")
        ),
        sa.CheckConstraint("method <> ''", name=op.f("ck_sector_backtest_method_named")),
        sa.ForeignKeyConstraint(
            ["job_run_id"], ["job_run.id"], name=op.f("fk_sector_backtest_job_run_id_job_run")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sector_backtest")),
    )
    op.create_index("ix_sector_backtest_taken_at", "sector_backtest", ["taken_at"], unique=False)
    op.create_table(
        "sector_backtest_month",
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("month_end", sa.Date(), nullable=False),
        sa.Column("factors", postgresql.ARRAY(sa.String(length=40)), nullable=False),
        sa.Column("sectors", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("windows", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sector_backtest.id"],
            name=op.f("fk_sector_backtest_month_run_id_sector_backtest"),
        ),
        sa.PrimaryKeyConstraint("run_id", "month_end", name=op.f("pk_sector_backtest_month")),
    )


def downgrade() -> None:
    # `alphapulse backtest sectors` rebuilds a backtest from stored bars and statements, so
    # dropping one loses nothing that cannot be had again.
    op.drop_table("sector_backtest_month")
    op.drop_index("ix_sector_backtest_taken_at", table_name="sector_backtest")
    op.drop_table("sector_backtest")
