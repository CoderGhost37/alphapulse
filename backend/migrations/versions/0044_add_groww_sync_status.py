"""add groww sync status

Revision ID: 0044
Revises: 0043
Create Date: 2026-11-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0044"
down_revision: str | None = "0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_STATUSES = ("ok", "expiring", "expired", "rejected", "missing", "unreadable", "unconfirmed")
NEW_STATUSES = (
    "ok",
    "expiring",
    "expired",
    "rejected",
    "needs_approval",
    "missing",
    "unreadable",
    "unconfirmed",
)


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _width(values: Sequence[str]) -> int:
    return max(len(value) for value in values)


def _swap(name: str, condition: str) -> None:
    op.drop_constraint(op.f(f"ck_provider_status_{name}"), "provider_status", type_="check")
    op.create_check_constraint(op.f(f"ck_provider_status_{name}"), "provider_status", condition)


def _statuses(old: Sequence[str], new: Sequence[str]) -> None:
    """The status column holds the longest value, so it is resized before its CHECK names it."""
    op.drop_constraint(op.f("ck_provider_status_loginstatus"), "provider_status", type_="check")
    op.alter_column(
        "provider_status",
        "status",
        type_=sa.String(_width(new)),
        existing_type=sa.String(_width(old)),
        existing_nullable=False,
    )
    op.create_check_constraint(
        op.f("ck_provider_status_loginstatus"), "provider_status", f"status IN ({_quoted(new)})"
    )


def upgrade() -> None:
    # Autogenerate does not see a changed CHECK on an existing table, so each is swapped by hand.
    _statuses(OLD_STATUSES, NEW_STATUSES)
    _swap(
        "answered_when_confirmed",
        "(http_status IS NOT NULL) "
        "OR status NOT IN ('ok', 'expiring', 'rejected', 'needs_approval')",
    )
    op.drop_constraint(
        op.f("ck_provider_status_expiry_unless_unread"), "provider_status", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_provider_status_expiry_when_valid"),
        "provider_status",
        "expires_at IS NOT NULL OR status NOT IN ('ok', 'expiring', 'expired')",
    )
    op.add_column(
        "provider_status", sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("provider_status", sa.Column("holdings", sa.Integer(), nullable=True))
    op.create_check_constraint(
        op.f("ck_provider_status_synced_with_count"),
        "provider_status",
        "(synced_at IS NULL) = (holdings IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_provider_status_holdings_not_negative"), "provider_status", "holdings >= 0"
    )


def downgrade() -> None:
    # Groww's row cannot be stated without the new status or columns. The next sync writes it.
    op.execute("DELETE FROM provider_status WHERE provider = 'groww'")
    op.drop_constraint(
        op.f("ck_provider_status_holdings_not_negative"), "provider_status", type_="check"
    )
    op.drop_constraint(
        op.f("ck_provider_status_synced_with_count"), "provider_status", type_="check"
    )
    op.drop_column("provider_status", "holdings")
    op.drop_column("provider_status", "synced_at")
    op.drop_constraint(
        op.f("ck_provider_status_expiry_when_valid"), "provider_status", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_provider_status_expiry_unless_unread"),
        "provider_status",
        "expires_at IS NOT NULL OR status IN ('missing', 'unreadable')",
    )
    _swap(
        "answered_when_confirmed",
        "(http_status IS NOT NULL) OR status NOT IN ('ok', 'expiring', 'rejected')",
    )
    _statuses(NEW_STATUSES, OLD_STATUSES)
