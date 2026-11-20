"""add fund explorer tables

Revision ID: 0038
Revises: 0037
Create Date: 2026-11-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "amfi_ter_line",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("nsdl_code", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("name_key", sa.String(), nullable=False),
        sa.Column("scheme_type", sa.String(), nullable=False),
        sa.Column("category", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_amfi_ter_line")),
        sa.UniqueConstraint("nsdl_code", "name_key", name=op.f("uq_amfi_ter_line_nsdl_code")),
    )
    op.create_index(op.f("ix_amfi_ter_line_name_key"), "amfi_ter_line", ["name_key"], unique=False)
    op.create_table(
        "amfi_ter",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("line_id", sa.Integer(), nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("ter_date", sa.Date(), nullable=False),
        sa.Column("regular_base", sa.Numeric(precision=10, scale=6), nullable=False),
        sa.Column("regular_total", sa.Numeric(precision=10, scale=6), nullable=False),
        sa.Column("direct_base", sa.Numeric(precision=10, scale=6), nullable=False),
        sa.Column("direct_total", sa.Numeric(precision=10, scale=6), nullable=False),
        sa.Column("components", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "date_trunc('month', ter_date)::date = month",
            name=op.f("ck_amfi_ter_ter_date_in_month"),
        ),
        sa.CheckConstraint(
            "extract(day FROM month) = 1", name=op.f("ck_amfi_ter_month_is_first_day")
        ),
        sa.ForeignKeyConstraint(
            ["line_id"],
            ["amfi_ter_line.id"],
            name=op.f("fk_amfi_ter_line_id_amfi_ter_line"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_amfi_ter_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_amfi_ter")),
        sa.UniqueConstraint("line_id", "month", name=op.f("uq_amfi_ter_line_id")),
    )
    op.create_table(
        "amfi_ter_file",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("job_run_id", sa.Integer(), nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=False),
        sa.Column("master_artifact_id", sa.Integer(), nullable=False),
        sa.Column("complete", sa.Boolean(), nullable=False),
        sa.Column("data_rows", sa.Integer(), nullable=False),
        sa.Column("last_ter_date", sa.Date(), nullable=True),
        sa.Column("lines", sa.Integer(), nullable=False),
        sa.Column("matched_lines", sa.Integer(), nullable=False),
        sa.Column("unmatched_lines", sa.Integer(), nullable=False),
        sa.Column("problems", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("changes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("unmatched", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint(
            "data_rows >= 0 AND lines >= 0 AND matched_lines >= 0 AND unmatched_lines >= 0",
            name=op.f("ck_amfi_ter_file_counts_not_negative"),
        ),
        sa.CheckConstraint(
            "extract(day FROM month) = 1", name=op.f("ck_amfi_ter_file_month_is_first_day")
        ),
        sa.CheckConstraint(
            "matched_lines + unmatched_lines = lines", name=op.f("ck_amfi_ter_file_lines_add_up")
        ),
        sa.ForeignKeyConstraint(
            ["job_run_id"], ["job_run.id"], name=op.f("fk_amfi_ter_file_job_run_id_job_run")
        ),
        sa.ForeignKeyConstraint(
            ["master_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_amfi_ter_file_master_artifact_id_raw_artifact"),
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_amfi_ter_file_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_amfi_ter_file")),
    )
    op.create_table(
        "amfi_ter_link",
        sa.Column("line_id", sa.Integer(), nullable=False),
        sa.Column("scheme_id", sa.Integer(), nullable=False),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("master_artifact_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["line_id"],
            ["amfi_ter_line.id"],
            name=op.f("fk_amfi_ter_link_line_id_amfi_ter_line"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["master_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_amfi_ter_link_master_artifact_id_raw_artifact"),
        ),
        sa.ForeignKeyConstraint(
            ["scheme_id"],
            ["scheme.id"],
            name=op.f("fk_amfi_ter_link_scheme_id_scheme"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("line_id", "scheme_id", name=op.f("pk_amfi_ter_link")),
    )
    op.create_index(
        op.f("ix_amfi_ter_link_scheme_id"), "amfi_ter_link", ["scheme_id"], unique=False
    )
    op.create_table(
        "fund_metric_snapshot",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("scheme_id", sa.Integer(), nullable=False),
        sa.Column("horizon_years", sa.Integer(), nullable=False),
        sa.Column("as_of", sa.Date(), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("navs", sa.Integer(), nullable=False),
        sa.Column("nav_sum", sa.Numeric(precision=30, scale=8), nullable=False),
        sa.Column("window_count", sa.Integer(), nullable=False),
        sa.Column("median", sa.Numeric(precision=24, scale=12), nullable=True),
        sa.Column("p10", sa.Numeric(precision=24, scale=12), nullable=True),
        sa.Column("p90", sa.Numeric(precision=24, scale=12), nullable=True),
        sa.Column("benchmarked", sa.Integer(), nullable=False),
        sa.Column("beats", sa.Integer(), nullable=False),
        sa.Column("point_start", sa.Date(), nullable=True),
        sa.Column("point_return", sa.Numeric(precision=24, scale=12), nullable=True),
        sa.Column("windows", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint(
            "(median IS NULL) = (p10 IS NULL) AND (median IS NULL) = (p90 IS NULL)",
            name=op.f("ck_fund_metric_snapshot_percentiles_together"),
        ),
        sa.CheckConstraint(
            "(point_return IS NULL) = (point_start IS NULL)",
            name=op.f("ck_fund_metric_snapshot_point_has_start"),
        ),
        sa.CheckConstraint(
            "beats <= benchmarked AND benchmarked <= window_count",
            name=op.f("ck_fund_metric_snapshot_beats_fit"),
        ),
        sa.CheckConstraint(
            "horizon_years IN (1, 3, 5)", name=op.f("ck_fund_metric_snapshot_horizon_known")
        ),
        sa.CheckConstraint(
            "window_count >= 0 AND navs > 0",
            name=op.f("ck_fund_metric_snapshot_counts_not_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["scheme_id"],
            ["scheme.id"],
            name=op.f("fk_fund_metric_snapshot_scheme_id_scheme"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fund_metric_snapshot")),
        sa.UniqueConstraint(
            "scheme_id", "horizon_years", name=op.f("uq_fund_metric_snapshot_scheme_id")
        ),
    )


def downgrade() -> None:
    op.drop_table("fund_metric_snapshot")
    op.drop_index(op.f("ix_amfi_ter_link_scheme_id"), table_name="amfi_ter_link")
    op.drop_table("amfi_ter_link")
    op.drop_table("amfi_ter_file")
    op.drop_table("amfi_ter")
    op.drop_index(op.f("ix_amfi_ter_line_name_key"), table_name="amfi_ter_line")
    op.drop_table("amfi_ter_line")
