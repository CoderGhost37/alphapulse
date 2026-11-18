"""add cap lists

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "cap_list",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("entries", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_cap_list_sha256_is_lowercase_hex")
        ),
        sa.CheckConstraint("entries > 0", name=op.f("ck_cap_list_has_entries")),
        sa.CheckConstraint(
            "extract(month FROM period_end) = 6 AND extract(day FROM period_end) = 30 "
            "OR extract(month FROM period_end) = 12 AND extract(day FROM period_end) = 31",
            name=op.f("ck_cap_list_period_ends_a_half_year"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cap_list")),
        sa.UniqueConstraint("sha256", name=op.f("uq_cap_list_sha256")),
    )
    op.create_table(
        "cap_list_capture",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("list_id", sa.Integer(), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["list_id"], ["cap_list.id"], name=op.f("fk_cap_list_capture_list_id_cap_list")
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_cap_list_capture_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cap_list_capture")),
    )
    op.create_table(
        "cap_list_entry",
        sa.Column("list_id", sa.Integer(), nullable=False),
        sa.Column("isin", sa.String(length=12), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("company_name", sa.String(), nullable=False),
        sa.Column(
            "category",
            sa.Enum(
                "large",
                "mid",
                "small",
                name="capcategory",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("average_crore", sa.Numeric(precision=38, scale=24), nullable=False),
        sa.CheckConstraint(
            "isin ~ '^IN[A-Z0-9]{9}[0-9]$'", name=op.f("ck_cap_list_entry_isin_is_indian")
        ),
        sa.CheckConstraint("average_crore > 0", name=op.f("ck_cap_list_entry_average_positive")),
        sa.CheckConstraint("rank > 0", name=op.f("ck_cap_list_entry_rank_positive")),
        sa.ForeignKeyConstraint(
            ["list_id"], ["cap_list.id"], name=op.f("fk_cap_list_entry_list_id_cap_list")
        ),
        sa.PrimaryKeyConstraint("list_id", "isin", name=op.f("pk_cap_list_entry")),
        sa.UniqueConstraint("list_id", "rank", name="uq_cap_list_entry_list_id_rank"),
    )


def downgrade() -> None:
    # Before any change: revision 0012 has nowhere to keep AMFI's lists.
    lists, entries, captures = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT (SELECT count(*) FROM cap_list), (SELECT count(*) FROM cap_list_entry), "
                "(SELECT count(*) FROM cap_list_capture)"
            )
        )
        .one()
    )
    if lists or entries or captures:
        raise RuntimeError(
            f"{lists} market-cap lists with {entries} entries and {captures} captures would be "
            "lost, which revision 0012 cannot store. Their files stay in the raw store. Remove "
            "the captures, then the entries, then the lists, first."
        )
    op.drop_table("cap_list_entry")
    op.drop_table("cap_list_capture")
    op.drop_table("cap_list")
