"""add research report and figure

Revision ID: 0029
Revises: 0028
Create Date: 2026-11-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "research_report",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column("broker", sa.String(length=200), nullable=False),
        sa.Column("report_date", sa.Date(), nullable=False),
        sa.Column(
            "rating",
            sa.Enum(
                "buy",
                "add",
                "hold",
                "reduce",
                "sell",
                "not_rated",
                name="reportrating",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("rating_text", sa.String(length=100), nullable=False),
        sa.Column("target_price", sa.Numeric(precision=20, scale=8), nullable=True),
        sa.Column("horizon_months", sa.SmallInteger(), nullable=True),
        sa.Column("entered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "broker <> '' AND broker = btrim(broker)",
            name=op.f("ck_research_report_broker_trimmed"),
        ),
        sa.CheckConstraint(
            "rating_text <> '' AND rating_text = btrim(rating_text)",
            name=op.f("ck_research_report_rating_text_trimmed"),
        ),
        sa.CheckConstraint(
            "changed_at >= entered_at", name=op.f("ck_research_report_changed_after_entry")
        ),
        sa.CheckConstraint(
            "horizon_months IS NULL OR (horizon_months BETWEEN 1 AND 60 "
            "AND target_price IS NOT NULL)",
            name=op.f("ck_research_report_horizon_of_a_target"),
        ),
        sa.CheckConstraint(
            "target_price > 0", name=op.f("ck_research_report_target_price_positive")
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["source_document.id"],
            name=op.f("fk_research_report_document_id_source_document"),
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instrument.id"],
            name=op.f("fk_research_report_instrument_id_instrument"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_research_report")),
        sa.UniqueConstraint(
            "document_id", "instrument_id", name=op.f("uq_research_report_document_id")
        ),
    )
    op.create_table(
        "report_figure",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("report_id", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "rating",
                "target",
                "estimate",
                name="reportfigurekind",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("fiscal_year", sa.SmallInteger(), nullable=True),
        sa.Column(
            "metric",
            sa.Enum(
                "revenue",
                "ebitda",
                "pat",
                "eps",
                name="estimatemetric",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=True,
        ),
        sa.Column("crore", sa.Numeric(precision=38, scale=24), nullable=True),
        sa.Column("rupees", sa.Numeric(precision=20, scale=8), nullable=True),
        sa.Column("parse_id", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("quote", sa.String(length=2000), nullable=False),
        sa.Column("policy", sa.String(length=40), nullable=False),
        sa.Column("match_start", sa.Integer(), nullable=False),
        sa.Column("match_end", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "(crore IS NOT NULL) = coalesce(metric <> 'eps', false)",
            name=op.f("ck_report_figure_crore_for_amounts"),
        ),
        sa.CheckConstraint(
            "(kind = 'estimate') = (fiscal_year IS NOT NULL)",
            name=op.f("ck_report_figure_year_of_an_estimate"),
        ),
        sa.CheckConstraint(
            "(kind = 'estimate') = (metric IS NOT NULL)",
            name=op.f("ck_report_figure_metric_of_an_estimate"),
        ),
        sa.CheckConstraint(
            "(rupees IS NOT NULL) = coalesce(metric = 'eps', false)",
            name=op.f("ck_report_figure_rupees_for_eps"),
        ),
        sa.CheckConstraint("policy <> ''", name=op.f("ck_report_figure_policy_named")),
        sa.CheckConstraint("quote <> ''", name=op.f("ck_report_figure_quote_not_empty")),
        sa.CheckConstraint(
            "fiscal_year BETWEEN 2000 AND 2099", name=op.f("ck_report_figure_fiscal_year_in_range")
        ),
        sa.CheckConstraint(
            "match_start >= 0 AND match_end > match_start", name=op.f("ck_report_figure_span_valid")
        ),
        sa.ForeignKeyConstraint(
            ["parse_id", "page_number"],
            ["document_page.parse_id", "document_page.page_number"],
            name=op.f("fk_report_figure_parse_id_document_page"),
        ),
        sa.ForeignKeyConstraint(
            ["report_id"],
            ["research_report.id"],
            name=op.f("fk_report_figure_report_id_research_report"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_report_figure")),
        sa.UniqueConstraint(
            "report_id",
            "kind",
            "fiscal_year",
            "metric",
            name="uq_report_figure_report_id_figure",
            postgresql_nulls_not_distinct=True,
        ),
    )


def downgrade() -> None:
    held = op.get_bind().execute(sa.text("SELECT count(*) FROM research_report")).scalar_one()
    if held:
        raise RuntimeError(
            f"{held} research reports and their cited figures would be lost, which revision "
            "0028 cannot store. Copy them out and delete them first."
        )
    op.drop_table("report_figure")
    op.drop_table("research_report")
