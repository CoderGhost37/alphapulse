"""Align the names of the two NOT NULL constraints left by the column rename in 0051.

PostgreSQL 18 records NOT NULL constraints by name. Earlier versions have no such
catalog rows, and a database upgraded from an earlier version may already use the new names.

Revision ID: 0057
Revises: 0056
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0057"
down_revision: str | None = "0056"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _rename(old: str, new: str) -> None:
    for table in ("auth_failure", "portfolio_unlock_failure"):
        old_name = f"{table}_{old}_not_null"
        exists = op.get_bind().scalar(
            sa.text(
                "SELECT 1 FROM pg_constraint WHERE conrelid = to_regclass(:table) "
                "AND contype = 'n' AND conname = :name"
            ),
            {"table": table, "name": old_name},
        )
        if exists:
            op.execute(
                f"ALTER TABLE {table} RENAME CONSTRAINT {old_name} TO {table}_{new}_not_null"
            )


def upgrade() -> None:
    _rename("client", "source")


def downgrade() -> None:
    _rename("source", "client")
