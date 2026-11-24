"""add portfolio lock

Revision ID: 0050
Revises: 0049
Create Date: 2026-11-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0050"
down_revision: str | None = "0049"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "portfolio_lock",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("set_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "starts_with(password_hash, 'scrypt$')",
            name=op.f("ck_portfolio_lock_password_hash_scheme"),
        ),
        sa.CheckConstraint("id = 1", name=op.f("ck_portfolio_lock_one_row")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_portfolio_lock")),
    )
    op.create_table(
        "portfolio_unlock_failure",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("client", sa.String(length=200), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_portfolio_unlock_failure")),
    )
    op.create_index(
        "ix_portfolio_unlock_failure_failed_at",
        "portfolio_unlock_failure",
        ["failed_at"],
        unique=False,
    )
    op.create_table(
        "portfolio_unlock",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("token_sha256", sa.LargeBinary(), nullable=False),
        sa.Column("auth_session_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "expires_at > created_at", name=op.f("ck_portfolio_unlock_expires_after_created")
        ),
        sa.CheckConstraint(
            "octet_length(token_sha256) = 32", name=op.f("ck_portfolio_unlock_token_sha256_length")
        ),
        sa.ForeignKeyConstraint(
            ["auth_session_id"],
            ["auth_session.id"],
            name=op.f("fk_portfolio_unlock_auth_session_id_auth_session"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_portfolio_unlock")),
        sa.UniqueConstraint("token_sha256", name=op.f("uq_portfolio_unlock_token_sha256")),
    )
    op.create_index(
        "ix_portfolio_unlock_auth_session_id", "portfolio_unlock", ["auth_session_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_portfolio_unlock_auth_session_id", table_name="portfolio_unlock")
    op.drop_table("portfolio_unlock")
    op.drop_index("ix_portfolio_unlock_failure_failed_at", table_name="portfolio_unlock_failure")
    op.drop_table("portfolio_unlock_failure")
    op.drop_table("portfolio_lock")
