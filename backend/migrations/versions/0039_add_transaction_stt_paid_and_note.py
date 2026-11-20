"""add transaction stt_paid and note

Revision ID: 0039
Revises: 0038
Create Date: 2026-11-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0039"
down_revision: str | None = "0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "transaction",
        sa.Column("stt_paid", sa.Boolean(), server_default="false", nullable=False),
    )
    op.add_column("transaction", sa.Column("note", sa.String(), nullable=True))
    op.create_check_constraint(
        op.f("ck_transaction_note_length"), "transaction", "char_length(note) <= 500"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_transaction_note_length"), "transaction", type_="check")
    op.drop_column("transaction", "note")
    op.drop_column("transaction", "stt_paid")
