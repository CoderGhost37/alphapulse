"""add research universe

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SOURCE_TABLES = (
    "transaction",
    "corporate_action",
    "cash_flow",
    "holding_snapshot",
    "market_day",
    "market_calendar_year",
    "raw_artifact",
    "macro_series",
)
OLD_SOURCES = (
    "amfi",
    "upstox",
    "groww",
    "cas",
    "manual",
    "sip_estimate",
    "world_bank",
    "imf",
    "mospi",
)
NEW_SOURCES = (*OLD_SOURCES, "nse_indices")


def _swap_source_check(values: Sequence[str]) -> None:
    # Autogenerate does not see a changed CHECK on an existing table, so swap each by hand.
    allowed = ", ".join(f"'{value}'" for value in values)
    for table in SOURCE_TABLES:
        name = op.f(f"ck_{table}_source")
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"source IN ({allowed})")


def upgrade() -> None:
    _swap_source_check(NEW_SOURCES)
    op.create_table(
        "sector",
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("nse_industry", sa.String(), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_sector")),
    )
    op.create_table(
        "index_import",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("index_code", sa.String(), nullable=False),
        sa.Column("as_of", sa.Date(), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=False),
        sa.Column(
            "imported_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("members", sa.Integer(), nullable=False),
        sa.Column("added", sa.Integer(), nullable=False),
        sa.Column("removed", sa.Integer(), nullable=False),
        sa.Column("skipped", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "members > 0 AND added >= 0 AND removed >= 0 AND skipped >= 0",
            name=op.f("ck_index_import_counts_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_index_import_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_index_import")),
        sa.UniqueConstraint("index_code", "as_of", name="uq_index_import_index_code_as_of"),
    )
    op.create_table(
        "instrument_sector",
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column("sector_code", sa.String(), nullable=False),
        sa.Column(
            "basis",
            sa.Enum(
                "industry",
                "name_rule",
                "manual",
                name="sectorbasis",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("nse_industry", sa.String(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instrument.id"],
            name=op.f("fk_instrument_sector_instrument_id_instrument"),
        ),
        sa.ForeignKeyConstraint(
            ["sector_code"], ["sector.code"], name=op.f("fk_instrument_sector_sector_code_sector")
        ),
        sa.PrimaryKeyConstraint("instrument_id", name=op.f("pk_instrument_sector")),
    )
    op.create_table(
        "index_membership",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("index_code", sa.String(), nullable=False),
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("added_by_import_id", sa.Integer(), nullable=False),
        sa.Column("removed_by_import_id", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "valid_to > valid_from", name=op.f("ck_index_membership_ends_after_start")
        ),
        sa.ForeignKeyConstraint(
            ["added_by_import_id"],
            ["index_import.id"],
            name=op.f("fk_index_membership_added_by_import_id_index_import"),
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instrument.id"],
            name=op.f("fk_index_membership_instrument_id_instrument"),
        ),
        sa.ForeignKeyConstraint(
            ["removed_by_import_id"],
            ["index_import.id"],
            name=op.f("fk_index_membership_removed_by_import_id_index_import"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_index_membership")),
    )
    op.create_index(
        "ix_index_membership_open",
        "index_membership",
        ["index_code", "instrument_id"],
        unique=True,
        postgresql_where=sa.text("valid_to IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_index_membership_open",
        table_name="index_membership",
        postgresql_where=sa.text("valid_to IS NULL"),
    )
    op.drop_table("index_membership")
    op.drop_table("instrument_sector")
    op.drop_table("index_import")
    op.drop_table("sector")
    op.execute(sa.text("DELETE FROM raw_artifact WHERE source = 'nse_indices'"))
    _swap_source_check(OLD_SOURCES)
