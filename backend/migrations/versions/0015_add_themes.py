"""add themes

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "theme",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column(
            "geography",
            sa.Enum(
                "global", "india", name="themegeography", native_enum=False, create_constraint=True
            ),
            nullable=False,
        ),
        sa.Column(
            "driver",
            sa.Enum(
                "rates",
                "inflation",
                "growth",
                "commodity",
                "currency",
                "trade",
                "fiscal",
                "regulation",
                "geopolitics",
                "weather",
                name="themedriver",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "direction",
            sa.Enum("up", "down", name="themedirection", native_enum=False, create_constraint=True),
            nullable=False,
        ),
        sa.Column(
            "horizon",
            sa.Enum(
                "under_6_months",
                "6_to_18_months",
                "over_18_months",
                name="themehorizon",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "stage",
            sa.Enum(
                "emerging",
                "underway",
                "mature",
                "fading",
                name="themestage",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("strength", sa.Integer(), nullable=False),
        sa.Column("review_by", sa.Date(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "active", "retired", name="themestatus", native_enum=False, create_constraint=True
            ),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "title <> '' AND title = btrim(title)", name=op.f("ck_theme_title_trimmed")
        ),
        sa.CheckConstraint("strength BETWEEN -2 AND 2", name=op.f("ck_theme_strength_in_range")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_theme")),
    )
    op.create_index("ix_theme_title_folded", "theme", [sa.text("lower(title)")], unique=True)
    op.create_table(
        "theme_evidence",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("theme_id", sa.Integer(), nullable=False),
        sa.Column("parse_id", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("quote", sa.String(length=2000), nullable=False),
        sa.Column("policy", sa.String(length=40), nullable=False),
        sa.Column("match_start", sa.Integer(), nullable=False),
        sa.Column("match_end", sa.Integer(), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("policy <> ''", name=op.f("ck_theme_evidence_policy_named")),
        sa.CheckConstraint("quote <> ''", name=op.f("ck_theme_evidence_quote_not_empty")),
        sa.CheckConstraint(
            "match_start >= 0 AND match_end > match_start",
            name=op.f("ck_theme_evidence_span_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["parse_id", "page_number"],
            ["document_page.parse_id", "document_page.page_number"],
            name=op.f("fk_theme_evidence_parse_id_document_page"),
        ),
        sa.ForeignKeyConstraint(
            ["theme_id"], ["theme.id"], name=op.f("fk_theme_evidence_theme_id_theme")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_theme_evidence")),
        sa.UniqueConstraint(
            "theme_id",
            "parse_id",
            "page_number",
            "match_start",
            "match_end",
            name="uq_theme_evidence_theme_id_place",
        ),
    )


def downgrade() -> None:
    # Before any change: revision 0014 has nowhere to keep themes.
    themes, evidence = (
        op.get_bind()
        .execute(
            sa.text("SELECT (SELECT count(*) FROM theme), (SELECT count(*) FROM theme_evidence)")
        )
        .one()
    )
    if themes or evidence:
        raise RuntimeError(
            f"{themes} themes with {evidence} pieces of evidence would be lost, which revision "
            "0014 cannot store. Remove the evidence, then the themes, first."
        )
    op.drop_table("theme_evidence")
    op.drop_table("theme")
