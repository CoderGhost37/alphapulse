"""add auth tables

Revision ID: 0031
Revises: 0030
Create Date: 2026-11-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "auth_credential",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("set_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "starts_with(password_hash, 'scrypt$')",
            name=op.f("ck_auth_credential_password_hash_scheme"),
        ),
        sa.CheckConstraint("id = 1", name=op.f("ck_auth_credential_one_row")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_credential")),
    )
    op.create_table(
        "auth_failure",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("client", sa.String(length=200), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_failure")),
    )
    op.create_index("ix_auth_failure_failed_at", "auth_failure", ["failed_at"], unique=False)
    op.create_table(
        "auth_session",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("token_sha256", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "expires_at > last_seen_at", name=op.f("ck_auth_session_expires_after_seen")
        ),
        sa.CheckConstraint(
            "last_seen_at >= created_at", name=op.f("ck_auth_session_seen_after_created")
        ),
        sa.CheckConstraint(
            "octet_length(token_sha256) = 32", name=op.f("ck_auth_session_token_sha256_length")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_session")),
        sa.UniqueConstraint("token_sha256", name=op.f("uq_auth_session_token_sha256")),
    )


def downgrade() -> None:
    op.drop_table("auth_session")
    op.drop_index("ix_auth_failure_failed_at", table_name="auth_failure")
    op.drop_table("auth_failure")
    op.drop_table("auth_credential")
