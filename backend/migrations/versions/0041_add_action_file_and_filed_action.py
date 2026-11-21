"""add action file and filed action

Revision ID: 0041
Revises: 0040
Create Date: 2026-11-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0041"
down_revision: str | None = "0040"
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
    "nse_indices",
    "fred",
    "sebi",
    "rbi",
    "pib",
)
NEW_SOURCES = (*OLD_SOURCES, "nse_file")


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
        "action_file",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=False),
        sa.Column("lines", sa.Integer(), nullable=False),
        sa.Column("added", sa.Integer(), nullable=False),
        sa.Column("already_stored", sa.Integer(), nullable=False),
        sa.Column("listed_by_upstox", sa.Integer(), nullable=False),
        sa.Column("dividends", sa.Integer(), nullable=False),
        sa.Column("other", sa.Integer(), nullable=False),
        sa.Column("problems", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint(
            "lines >= 0 AND added >= 0 AND already_stored >= 0"
            " AND listed_by_upstox >= 0 AND dividends >= 0 AND other >= 0",
            name=op.f("ck_action_file_counts_not_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_action_file_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_action_file")),
    )
    op.create_table(
        "filed_action",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "dividend",
                "bonus",
                "split",
                "rights",
                name="listedaction",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("ex_date", sa.Date(), nullable=False),
        sa.Column("ratio_from", sa.Integer(), nullable=False),
        sa.Column("ratio_to", sa.Integer(), nullable=False),
        sa.Column("record_date", sa.Date(), nullable=True),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("action_file_id", sa.Integer(), nullable=False),
        sa.Column("line", sa.Integer(), nullable=False),
        sa.CheckConstraint("kind IN ('bonus', 'split')", name=op.f("ck_filed_action_share_action")),
        sa.CheckConstraint(
            "ratio_from > 0 AND ratio_to > 0", name=op.f("ck_filed_action_ratio_positive")
        ),
        sa.ForeignKeyConstraint(
            ["action_file_id"],
            ["action_file.id"],
            name=op.f("fk_filed_action_action_file_id_action_file"),
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instrument.id"],
            name=op.f("fk_filed_action_instrument_id_instrument"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_filed_action")),
        sa.UniqueConstraint(
            "instrument_id",
            "kind",
            "ex_date",
            "ratio_from",
            "ratio_to",
            name="uq_filed_action_instrument_kind_ex_date_ratio",
        ),
    )


def downgrade() -> None:
    held = op.get_bind().execute(sa.text("SELECT count(*) FROM action_file")).scalar_one()
    if held:
        raise RuntimeError(
            f"{held} uploaded corporate actions files would be lost, which revision 0040 cannot "
            "store. Upload them again after upgrading."
        )
    op.drop_table("filed_action")
    op.drop_table("action_file")
    # A ledger action that matched a file keeps its artifact id, so it cannot be deleted here.
    op.execute(
        "UPDATE corporate_action SET raw_artifact_id = NULL WHERE raw_artifact_id IN "
        "(SELECT id FROM raw_artifact WHERE source = 'nse_file')"
    )
    op.execute("DELETE FROM raw_artifact WHERE source = 'nse_file'")
    _swap_source_check(OLD_SOURCES)
