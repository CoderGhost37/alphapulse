"""add news item

Revision ID: 0036
Revises: 0035
Create Date: 2026-11-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0036"
down_revision: str | None = "0035"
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
)
NEW_SOURCES = (*OLD_SOURCES, "sebi", "rbi", "pib")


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
        "news_item",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "source",
            sa.Enum(
                "upstox",
                "sebi",
                "rbi_press_releases",
                "rbi_notifications",
                "pib_press_releases",
                name="newssource",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("external_id", sa.String(length=2000), nullable=False),
        sa.Column("heading", sa.String(length=500), nullable=False),
        sa.Column("summary", sa.String(length=1000), nullable=True),
        sa.Column("link", sa.String(length=2000), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_sent", sa.Boolean(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=False),
        sa.CheckConstraint("external_id <> ''", name=op.f("ck_news_item_external_id_not_empty")),
        sa.CheckConstraint(
            "heading <> '' AND heading = btrim(heading)", name=op.f("ck_news_item_heading_trimmed")
        ),
        sa.CheckConstraint("link ~ '^https?://'", name=op.f("ck_news_item_link_is_web")),
        sa.CheckConstraint(
            "summary <> '' AND summary = btrim(summary)", name=op.f("ck_news_item_summary_trimmed")
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_news_item_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_news_item")),
        sa.UniqueConstraint("source", "external_id", name="uq_news_item_source_external_id"),
    )
    op.create_index("ix_news_item_published_at", "news_item", ["published_at"], unique=False)
    op.create_table(
        "news_item_instrument",
        sa.Column("news_item_id", sa.Integer(), nullable=False),
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instrument.id"],
            name=op.f("fk_news_item_instrument_instrument_id_instrument"),
        ),
        sa.ForeignKeyConstraint(
            ["news_item_id"],
            ["news_item.id"],
            name=op.f("fk_news_item_instrument_news_item_id_news_item"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "news_item_id", "instrument_id", name=op.f("pk_news_item_instrument")
        ),
    )
    op.create_index(
        "ix_news_item_instrument_instrument_id",
        "news_item_instrument",
        ["instrument_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_news_item_instrument_instrument_id", table_name="news_item_instrument")
    op.drop_table("news_item_instrument")
    op.drop_index("ix_news_item_published_at", table_name="news_item")
    op.drop_table("news_item")
    # The feeds' responses go with the items read from them; Upstox's stay with its source.
    op.execute("DELETE FROM raw_artifact WHERE source IN ('sebi', 'rbi', 'pib')")
    _swap_source_check(OLD_SOURCES)
