"""Add cas_import, one row for each CAMS and KFintech Detailed CAS imported into the ledger.

Revision ID: 0058
Revises: 0057
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0058"
down_revision: str | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "cas_import",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("file_type", sa.String(), nullable=False),
        sa.Column("period_from", sa.Date(), nullable=True),
        sa.Column("period_to", sa.Date(), nullable=False),
        sa.Column("parser", sa.String(), nullable=False),
        sa.Column("digest", sa.String(), nullable=False),
        sa.Column("folios", sa.Integer(), nullable=False),
        sa.Column("schemes", sa.Integer(), nullable=False),
        sa.Column("imported", sa.Integer(), nullable=False),
        sa.Column("already_imported", sa.Integer(), nullable=False),
        sa.Column("blocked", sa.Integer(), nullable=False),
        sa.Column("transactions_added", sa.Integer(), nullable=False),
        sa.Column("transactions_on_file", sa.Integer(), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint(
            "folios >= 0 AND schemes >= 0 AND imported >= 0 AND already_imported >= 0 "
            "AND blocked >= 0 AND transactions_added >= 0 AND transactions_on_file >= 0",
            name=op.f("ck_cas_import_counts_not_negative"),
        ),
        sa.CheckConstraint(
            "period_from IS NULL OR period_from <= period_to",
            name=op.f("ck_cas_import_period_in_order"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cas_import")),
    )


def downgrade() -> None:
    op.drop_table("cas_import")
