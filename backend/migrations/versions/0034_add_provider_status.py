"""add provider status

Revision ID: 0034
Revises: 0033
Create Date: 2026-11-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "provider_status",
        sa.Column(
            "provider",
            sa.Enum("upstox", "groww", name="provider", native_enum=False, create_constraint=True),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "ok",
                "expiring",
                "expired",
                "rejected",
                "missing",
                "unreadable",
                "unconfirmed",
                name="loginstatus",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("detail", sa.String(length=500), nullable=True),
        sa.CheckConstraint(
            "(http_status IS NOT NULL) OR status NOT IN ('ok', 'expiring', 'rejected')",
            name=op.f("ck_provider_status_answered_when_confirmed"),
        ),
        sa.CheckConstraint(
            "expires_at IS NOT NULL OR status IN ('missing', 'unreadable')",
            name=op.f("ck_provider_status_expiry_unless_unread"),
        ),
        sa.CheckConstraint(
            "http_status BETWEEN 100 AND 599", name=op.f("ck_provider_status_http_status_valid")
        ),
        sa.PrimaryKeyConstraint("provider", name=op.f("pk_provider_status")),
    )


def downgrade() -> None:
    # The next upstox_token_check writes the status again, so nothing is lost.
    op.drop_table("provider_status")
