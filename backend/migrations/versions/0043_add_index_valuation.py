"""add index valuation

Revision ID: 0043
Revises: 0042
Create Date: 2026-11-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0043"
down_revision: str | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "valuation_upload",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("index_code", sa.String(), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("first_day", sa.Date(), nullable=True),
        sa.Column("last_day", sa.Date(), nullable=True),
        sa.Column("added", sa.Integer(), nullable=False),
        sa.Column("revised", sa.Integer(), nullable=False),
        sa.Column("unchanged", sa.Integer(), nullable=False),
        sa.Column("rejected", sa.Integer(), nullable=False),
        sa.Column("rejected_lines", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint(
            "added >= 0 AND revised >= 0 AND unchanged >= 0 AND rejected >= 0",
            name=op.f("ck_valuation_upload_counts_not_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_valuation_upload_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_valuation_upload")),
    )
    op.create_table(
        "index_valuation",
        sa.Column("index_code", sa.String(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("pe", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("pb", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("div_yield", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("upload_id", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "div_yield >= 0", name=op.f("ck_index_valuation_div_yield_not_negative")
        ),
        sa.CheckConstraint("pb > 0", name=op.f("ck_index_valuation_pb_above_0")),
        sa.CheckConstraint("pe > 0", name=op.f("ck_index_valuation_pe_above_0")),
        sa.ForeignKeyConstraint(
            ["upload_id"],
            ["valuation_upload.id"],
            name=op.f("fk_index_valuation_upload_id_valuation_upload"),
        ),
        sa.PrimaryKeyConstraint("index_code", "day", name=op.f("pk_index_valuation")),
    )


def downgrade() -> None:
    op.drop_table("index_valuation")
    op.drop_table("valuation_upload")
