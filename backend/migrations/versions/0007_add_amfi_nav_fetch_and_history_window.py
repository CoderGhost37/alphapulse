"""add amfi nav fetch and history window

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "amfi_history_window",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("amc_id", sa.Integer(), nullable=False),
        sa.Column("from_date", sa.Date(), nullable=False),
        sa.Column("to_date", sa.Date(), nullable=False),
        sa.Column(
            "scheme_codes", postgresql.ARRAY(sa.Integer()), server_default="{}", nullable=False
        ),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "done",
                "failed",
                name="historywindowstatus",
                native_enum=False,
                create_constraint=True,
            ),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=True),
        sa.Column("rows_changed", sa.Integer(), nullable=True),
        sa.Column("disagreements", sa.Integer(), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.String(), nullable=True),
        sa.CheckConstraint(
            "(status = 'done') = (raw_artifact_id IS NOT NULL AND rows_changed IS NOT NULL)",
            name=op.f("ck_amfi_history_window_done_has_result"),
        ),
        sa.CheckConstraint(
            "status <> 'failed' OR error IS NOT NULL",
            name=op.f("ck_amfi_history_window_failure_has_reason"),
        ),
        sa.CheckConstraint("amc_id > 0", name=op.f("ck_amfi_history_window_amc_id_positive")),
        sa.CheckConstraint(
            "to_date >= from_date AND to_date - from_date < 90",
            name=op.f("ck_amfi_history_window_at_most_90_days"),
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_amfi_history_window_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_amfi_history_window")),
        sa.UniqueConstraint(
            "amc_id",
            "from_date",
            "to_date",
            "scheme_codes",
            name="uq_amfi_history_window_amc_id_dates_scheme_codes",
        ),
    )
    op.create_table(
        "amfi_nav_fetch",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("job_run_id", sa.Integer(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=False),
        sa.Column("last_modified", sa.DateTime(timezone=True), nullable=True),
        sa.Column("etag", sa.String(), nullable=True),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=True),
        sa.Column("data_rows", sa.Integer(), nullable=True),
        sa.Column("problems", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("newest_nav_date", sa.Date(), nullable=True),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("schemes_at_business_date", sa.Integer(), nullable=False),
        sa.Column("dormant_schemes", sa.Integer(), nullable=False),
        sa.Column("checks", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint(
            "(http_status = 200) = (data_rows IS NOT NULL)",
            name=op.f("ck_amfi_nav_fetch_rows_when_fetched"),
        ),
        sa.CheckConstraint(
            "(http_status = 200) = (raw_artifact_id IS NOT NULL)",
            name=op.f("ck_amfi_nav_fetch_artifact_when_fetched"),
        ),
        sa.CheckConstraint("data_rows >= 0", name=op.f("ck_amfi_nav_fetch_data_rows_not_negative")),
        sa.CheckConstraint(
            "http_status IN (200, 304)", name=op.f("ck_amfi_nav_fetch_http_status_known")
        ),
        sa.CheckConstraint(
            "schemes_at_business_date >= 0 AND dormant_schemes >= 0",
            name=op.f("ck_amfi_nav_fetch_counts_not_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["job_run_id"], ["job_run.id"], name=op.f("fk_amfi_nav_fetch_job_run_id_job_run")
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_amfi_nav_fetch_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_amfi_nav_fetch")),
        sa.UniqueConstraint("job_run_id", name=op.f("uq_amfi_nav_fetch_job_run_id")),
    )


def downgrade() -> None:
    op.drop_table("amfi_nav_fetch")
    op.drop_table("amfi_history_window")
