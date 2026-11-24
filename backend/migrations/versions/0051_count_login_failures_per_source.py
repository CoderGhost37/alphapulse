"""count login failures per source

Revision ID: 0051
Revises: 0050
Create Date: 2026-11-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0051"
down_revision: str | None = "0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FAILURES = ("auth_failure", "portfolio_unlock_failure")
_CREDENTIALS = ("auth_credential", "portfolio_lock")


def upgrade() -> None:
    # A row with no address cannot be counted against a source; it is at most 15 minutes of
    # throttle state.
    op.execute("DELETE FROM auth_failure WHERE client IS NULL")
    op.execute("DELETE FROM portfolio_unlock_failure WHERE client IS NULL")
    for table in _FAILURES:
        op.alter_column(table, "client", new_column_name="source", nullable=False)
    for table in _CREDENTIALS:
        op.drop_column(table, "locked_until")


def downgrade() -> None:
    for table in _CREDENTIALS:
        op.add_column(table, sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))
    for table in _FAILURES:
        op.alter_column(table, "source", new_column_name="client", nullable=True)
